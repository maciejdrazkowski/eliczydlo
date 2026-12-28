"""Brama rodzaju księgi w wierszu poleceń.

Błąd wyglądał tak: `eliczydlo --config <spółka> kpir
remanent --spis-pusty` kończyło się kodem 0 i pisało pozycję 1 KPiR do
bazy spółki z o.o. Program pisał do księgi, której ten podmiot nie
prowadzi, i meldował sukces — a okno takiej pozycji w
nawigacji spółce w ogóle nie pokazuje (`gui.okno_glowne.grupy_nawigacji`,
tabela).

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia
właściciel, i mierzą trzy rzeczy naraz: kod wyjścia niezerowy, zdanie z
instrukcją (zasada programu) zamiast traceback, i BAZĘ — po odmowie ma w
niej nie być ani jednego wiersza, bo odmowa pada przed `_otworz_baze`.

MUTACJA-DOWOD — cel: gałąź `else: pod_brama = args
.kpir_polecenie is not None` w dyspozytorze `eliczydlo/__main__.py`,
zwężona do `args.kpir_polecenie not in (None, "remanent")`, czyli
zdjęcie bramki z JEDNEGO polecenia — tego z opisanego błędu. Mutacja
zastosowana: czerwieni się
`test_remanent_na_spolce_odmawia_i_nie_pisze_do_bazy`
(kod 0 i wiersz w `kpir_wpis`) i przypadek `[kpir remanent --rok]`
listy `_POLECENIA_KPIR`; reszta pliku zostaje zielona — pozostałe
polecenia toru KPiR, cały tor `ksiegi` (osobna bramka) i polecenia
świadomie poza bramą. Mutacja cofnięta: bieg zielony.
"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)

#: Polecenia toru KPiR — spółka ma dostać na każdym odmowę. Lista ma co
#: najmniej jedno polecenie na każde podpolecenie `kpir` z parsera (pilnuje
#: tego `test_brama_kpir_zna_kazde_podpolecenie_z_parsera`); polecenia świadomie
#: poza bramą mierzy `test_poza_brama_*` niżej.
_POLECENIA_KPIR: tuple[tuple[str, ...], ...] = (
    ("kpir", "remanent", "--rok", "2027", "--data", "2027-01-01",
     "--wartosc", "0", "--spis-pusty"),
    ("kpir", "zaksieguj", "przychod", "--rok", "2027", "--miesiac", "2027-01",
     "--data", "2027-01-10", "--nip", "1111111111", "--nazwa", "Kontrahent",
     "--opis", "usługa", "--kwota", "1000.00"),
    ("kpir", "zaksieguj", "zakup-zagraniczny", "--numer", "DA-0010",
     "--dostawca", "Dostawca Alfa Ireland", "--kraj", "IE", "--nr-vat", "IE1234567FA", "--adres-dostawcy", "Testowa 1, Dublin",
     "--data-wystawienia", "2027-01-10", "--data-wykonania", "2027-01-10", "--data-zaplaty", "2027-01-10",
     "--waluta", "PLN", "--netto", "100.00", "--potwierdzam-art-28b"),
    ("kpir", "zamknij", "--okres", "2027-01"),
    ("kpir", "status", "--rok", "2027"),
    ("kpir", "remanent-koncowy", "--rok", "2027", "--data", "2027-12-31",
     "--wartosc", "0", "--spis-pusty"),
    ("kpir", "zamknij-rok", "--rok", "2027"),
    ("kpir", "eksportuj", "remanenty"),
    ("kpir", "eksportuj", "zamkniecia"),
    ("kpir", "wydruk", "--rok", "2027"),
    # Granica biegnie WEWNĄTRZ `srodek-trwaly` (i wewnątrz grupy
    # `srodki-trwale`, która od jest tą samą drogą — decyzja
    #). Zbycie zapisuje skutki w KPiR i wyłącza je z podstawy składki
    # zdrowotnej PRZEDSIĘBIORCY, a tor bilansowy nie ma odpowiednika tej
    # czynności — nie ma czego zawołać, więc odmowa jest tu jedyną
    # prawdziwą odpowiedzią.
    #
    # `odpis` z tej listy WYSZEDŁ w paczce: nie jest już odmową, tylko
    # rozgałęzieniem (spółka księguje ratę bilansową dekretem). Dowodzi
    # tego para testów w `test_cli_srodki_trwale.py` — spółka dostaje
    # dekret i ZERO wierszy KPiR, jednoosobowa działalność odwrotnie.
    ("kpir", "srodek-trwaly", "zbycie", "--id", "1", "--data", "2027-06-30",
     "--przyczyna", "S", "--dokument", "FV/2027/9"),
    ("srodki-trwale", "zbycie", "--id", "1", "--data", "2027-06-30",
     "--przyczyna", "S", "--dokument", "FV/2027/9"),
    ("podatki", "zaliczka", "--miesiac", "2027-01"),
    ("podatki", "pit36l", "--rok", "2027"),
    ("podatki", "pit36", "--rok", "2027"),
    ("podatki", "danina-solidarnosciowa", "--rok", "2027"),
    ("podatki", "skladka-roczna", "--rok-skladkowy", "2027"),
    ("podatki", "profil", "pokaz"),
    ("podatki", "profil", "zapisz", "--od", "2027-01-01",
     "--forma-opodatkowania", "liniowy", "--status-vat", "czynny",
     "--czestotliwosc-jpk", "miesieczna", "--kod-urzedu-skarbowego", "0202",
     "--nazwa-urzedu", "US", "--adres-urzedu", "ul. Testowa 1"),
    ("jpk", "pkpir", "--rok", "2027"),
    ("kpir", "korekta-vat", "--rok", "2027"),
    ("kpir", "reprezentacja", "--faktura-id", "1"),
    ("kpir", "reguly-zakupu", "lista"),
    ("kpir", "natura", "--wpis", "1", "--kwota", "0"),
    ("kpir", "remanent-miesieczny", "--rok", "2027", "--miesiac", "2027-01", "--wartosc", "0"),
    ("kpir", "remanent-miesieczny-wycofaj", "--miesiac", "2027-01", "--potwierdzam"),
    ("srodki-trwale", "odpis-storno", "--id", "1", "--miesiac", "2027-02"),
    ("srodki-trwale", "wpisy-zbycia"),
    ("srodki-trwale", "nie-srodek", "--faktura-id", "1", "--uzasadnienie", "towar handlowy"),
    ("ryczalt", "ewidencja", "--rok", "2027"),
    ("ryczalt", "jpk-ewp", "--od", "2027-01-01", "--do", "2027-01-31"),
    ("ryczalt", "pit28", "--rok", "2027"),
    ("podatki", "pit36l-xml", "--rok", "2027"),
    ("podatki", "pit36-xml", "--rok", "2027"),
)

#: Polecenia toru ksiąg rachunkowych — jednoosobowa działalność ma
#: dostać na każdym odmowę. Cała grupa `ksiegi` jest pod bramą, bez
#: wyjątku, więc lista ma co najmniej jedno polecenie na każde podpolecenie
#: z parsera (pilnuje tego `test_brama_ksiegi_zna_kazde_podpolecenie_z_parsera`).
_POLECENIA_KSIEGI: tuple[tuple[str, ...], ...] = (
    ("ksiegi", "okres", "otworz", "--nazwa", "2027",
     "--od", "2027-01-01", "--do", "2027-12-31"),
    ("ksiegi", "okres", "lista"),
    ("ksiegi", "likwidacja", "otworz", "--data", "2027-09-30", "--podstawa", "uchwala 1/2027"),
    ("ksiegi", "konto", "zasiej", "--od", "2027-01-01"),
    ("ksiegi", "konto", "lista"),
    ("ksiegi", "reguly-konta", "lista"),
    ("ksiegi", "reguly-konta", "dodaj", "--nip", "1111111111", "--konto", "402", "--odliczenie", "pelne"),
    ("ksiegi", "reguly-konta", "usun", "--id", "1"),
    ("ksiegi", "dekret", "lista", "--okres", "1"),
    ("ksiegi", "bilans-otwarcia", "--okres", "1",
     "--pozycja", "130:Wn:5000,00", "--pozycja", "800:Ma:5000,00"),
    ("ksiegi", "amortyzacja", "plan", "--srodek", "1"),
    ("ksiegi", "obroty", "--okres", "1"),
    ("ksiegi", "ksiega", "--okres", "1", "--konto", "130"),
    ("ksiegi", "rozrachunki", "lista"),
    ("ksiegi", "polityka"),
    ("ksiegi", "zamknij", "--okres", "1", "--zatwierdzono", "2028-02-01"),
    ("ksiegi", "wynik-rozlicz", "--data", "2027-12-31", "--konto", "820", "--opis", "wynik 2027"),
    ("ksiegi", "sprawozdanie"),
    ("ksiegi", "progi", "--okres", "1"),
    ("ksiegi", "zatrudnienie", "--okres", "1", "--etaty", "3", "--oswiadczyl", "Testowy Kierownik",
     "--dzien", "2028-01-20"),
    ("ksiegi", "podpis", "--okres", "1", "--podpisal", "Testowy Prezes", "--dzien", "2028-03-15"),
    ("ksiegi", "osoba", "pokaz"),
    ("ksiegi", "wydruk-dziennika", "--okres", "1"),
    ("ksiegi", "status-roku", "--okres", "1", "--kategoria", "mikro", "--osoba", "Testowy Kierownik",
     "--dzien", "2028-01-20"),
    ("ksiegi", "wycena", "zobowiazania", "--okres", "1"),
    ("ksiegi", "wycena", "lista", "--okres", "1"),
    ("ksiegi", "wycena", "cofnij", "--wycena", "1"),
)


def _podmiot(katalog: Path, forma: str) -> inicjacja.WynikZalozenia:
    """Podmiot założony PROCEDURĄ startu, nie ręcznie sklejonym
    `config.toml`: brama pyta `cfg.rodzaj_ksiegi`, a ten wyprowadza się z
    `forma_prawna`, którą wpisuje właśnie procedura."""
    return inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(f"założenie podmiotu {forma}"),
        nip=NIP_TESTOWY,
        nazwa="Testowy Podmiot",
        data_rozpoczecia=_START,
        forma_prawna=forma,
    )


@pytest.fixture
def spolka(tmp_path: Path) -> inicjacja.WynikZalozenia:
    return _podmiot(tmp_path / "spolka", "sp_zoo")


@pytest.fixture
def jdg(tmp_path: Path) -> inicjacja.WynikZalozenia:
    return _podmiot(tmp_path / "jdg", "jdg")


def _licz(sciezka_bazy: Path, tabela: str) -> int:
    """Wierszy w tabeli — bez migracji, na bazie taką, jaką zostawiło
    polecenie. `sqlite3.connect` sam by plik STWORZYŁ, więc brak pliku
    jest tu odpowiedzią, a nie awarią odczytu."""
    if not sciezka_bazy.exists():
        return 0
    conn: sqlite3.Connection = db.polacz(sciezka_bazy)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0])
    finally:
        conn.close()


# ---------------------------------------------------------------------
# Polecenie z opisanego błędu
# ---------------------------------------------------------------------


def test_remanent_na_spolce_odmawia_i_nie_pisze_do_bazy(
    spolka: inicjacja.WynikZalozenia, capsys: pytest.CaptureFixture[str]
) -> None:
    """Dokładnie to polecenie, które opisany błąd wymienia z nazwy.

    Sam kod wyjścia nie wystarcza: usterką było, że w bazie spółki
    POWSTAWAŁA pozycja 1 KPiR. Test pyta więc bazę, a nie tylko wydruk —
    bramka, która odmawia PO zapisie, przeszłaby asercję kodu wyjścia i
    zostawiła usterkę na miejscu."""
    przed = _licz(spolka.sciezka_bazy, "kpir_wpis")
    assert przed == 0

    kod = main([
        "--config", str(spolka.plik_config),
        "kpir", "remanent", "--rok", "2027", "--data", "2027-01-01",
        "--wartosc", "0", "--spis-pusty",
    ])

    assert kod != 0
    assert _licz(spolka.sciezka_bazy, "kpir_wpis") == 0
    wydruk = capsys.readouterr().out
    assert "ksiegi_handlowe" in wydruk
    assert "CO ZROBIĆ" in wydruk
    assert "Traceback" not in wydruk


def test_odmowa_ksiag_na_jdg_nie_otwiera_okresu_obrotowego(
    jdg: inicjacja.WynikZalozenia, capsys: pytest.CaptureFixture[str]
) -> None:
    """Lustro tego błędu po drugiej stronie: polecenie ZAPISUJĄCE z toru
    ksiąg rachunkowych na jednoosobowej działalności. Ta strona nie była
    zepsuta w bazie (dekretacja miała już `wymagaj_ksiegi_handlowe`), ale
    okres obrotowy zakładało `uslugi.ksiegi` bez żadnego pytania o formę
    — i to jest ten wiersz, którego po odmowie ma nie być."""
    kod = main([
        "--config", str(jdg.plik_config),
        "ksiegi", "okres", "otworz", "--nazwa", "2027",
        "--od", "2027-01-01", "--do", "2027-12-31",
    ])

    assert kod != 0
    assert _licz(jdg.sciezka_bazy, "okres_obrotowy") == 0
    wydruk = capsys.readouterr().out
    assert "kpir" in wydruk
    assert "CO ZROBIĆ" in wydruk
    assert "Traceback" not in wydruk


# ---------------------------------------------------------------------
# Para na każdą zbramkowaną grupę
# ---------------------------------------------------------------------


@pytest.mark.parametrize("polecenie", _POLECENIA_KPIR, ids=lambda p: " ".join(p[:3]))
def test_spolka_dostaje_odmowe_na_torze_kpir(
    spolka: inicjacja.WynikZalozenia,
    polecenie: tuple[str, ...],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Każde podpolecenie toru KPiR odmawia spółce — kodem niezerowym i
    zdaniem, które mówi CZYM ten podmiot jest i co zrobić zamiast."""
    kod = main(["--config", str(spolka.plik_config), *polecenie])

    assert kod != 0
    wydruk = capsys.readouterr().out
    assert "sp_zoo" in wydruk
    assert "CO ZROBIĆ" in wydruk
    assert "Traceback" not in wydruk


@pytest.mark.parametrize("polecenie", _POLECENIA_KSIEGI, ids=lambda p: " ".join(p[:3]))
def test_jdg_dostaje_odmowe_na_torze_ksiag(
    jdg: inicjacja.WynikZalozenia,
    polecenie: tuple[str, ...],
    capsys: pytest.CaptureFixture[str],
) -> None:
    kod = main(["--config", str(jdg.plik_config), *polecenie])

    assert kod != 0
    wydruk = capsys.readouterr().out
    assert "jdg" in wydruk
    assert "CO ZROBIĆ" in wydruk
    assert "Traceback" not in wydruk


# ---------------------------------------------------------------------
# Świadomie POZA bramą
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "polecenie",
    [
        # Ewidencja środków trwałych jest JEDNA dla obu form — spółka
        # wprowadza do niej majątek tym poleceniem, żeby mieć co
        # amortyzować bilansowo (`test_cli_ksiegi_amortyzacja.py`).
        ("kpir", "srodek-trwaly", "lista"),
        ("kpir", "srodek-trwaly", "przyjmij", "--nazwa", "Serwer",
         "--kst", "491", "--data", "2027-01-15", "--wartosc", "12000.00",
         "--stawka", "0.20"),
        ("kpir", "eksportuj", "srodki-trwale"),
        # Grupa `srodki-trwale` — ta sama ewidencja pod
        # nazwą, która nie mówi spółce nieprawdy o jej księdze.
        ("srodki-trwale", "lista"),
        ("srodki-trwale", "przyjmij", "--nazwa", "Serwer",
         "--kst", "491", "--data", "2027-01-15", "--wartosc", "12000.00",
         "--stawka", "0.20"),
        ("srodki-trwale", "eksportuj"),
        # Wpłaty obejmują VAT (`podatki.wplaty.RODZAJE`), a VAT płacą obie
        # formy.
        ("podatki", "wplata", "lista"),
        # Almanach przepisów — nie mówi nic o TYM podmiocie.
        ("podatki", "reguly"),
        # Decyzje organu o ratach (VAT i ZUS DRA) i zakupy sprzed utraty zwolnienia: skrzynka i ekran
        # VAT i JPK wołają dla spółki te same usługi, które nie mają bramy KPiR.
        ("podatki", "decyzja", "lista"),
        ("podatki", "zwiazek-zakupu", "lista"),
        # Status VAT na dzień jest wspólny dla obu form; reszta `profil` zostaje pod bramą (`_POLECENIA_KPIR`).
        ("podatki", "profil", "status"),
        # Kod QR zobowiązań kroku 6 dla obu form: ekran Płatności pokazuje spółce
        # CIT i składki DRA, więc bramka KPiR nie może jej odmawiać całej komendy.
        ("podatki", "qr-przelew", "--okres", "2027-01", "--rodzaj", "skladki_zus_platnika"),
        # Proces miesięczny jest JEDEN dla obu form od 
        #: `uslugi.rozliczenie.stan_miesiaca` rozgałęzia
        # się w środku i liczy spółce jej własne siedem kroków, a nie
        # PIT-36L ze składką zdrowotną przedsiębiorcy. Wcześniej
        # stała tu odmowa i to ona była defektem:
        # odpowiadała o kroku 6 z siedmiu, milcząc o pozostałych
        # sześciu.
        ("rozliczenie", "status", "--okres", "2027-01"),
    ],
    ids=lambda p: " ".join(p),
)
def test_poza_brama_spolka_przechodzi(
    spolka: inicjacja.WynikZalozenia,
    polecenie: tuple[str, ...],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Brama nie wolno jej rozlać na polecenia wspólne obu formom.

    Asercja idzie po TREŚCI odmowy, nie po samym kodzie wyjścia:
    `podatki reguly` kończy się jedynką, gdy zestaw reguł na dziś jest
    niepełny, i to jest jego normalna odpowiedź, nie bramka."""
    main(["--config", str(spolka.plik_config), *polecenie])

    wydruk = capsys.readouterr().out
    assert "a nie podatkową księgę przychodów i rozchodów" not in wydruk


def test_jpk_uzgodnij_na_spolce_odmawia_zamiast_raportu_z_pusta_ksiega(
    spolka: inicjacja.WynikZalozenia, capsys: pytest.CaptureFixture[str]
) -> None:
    """Uzgodnienie zestawia KPiR, a spółka z o.o. jej nie prowadzi. Polecenie ma odmówić kodem 1 zdaniem o księdze
    i nie drukować raportu. Przed poprawką CLI woła moduł domenowy wprost, omija bramkę księgi i drukuje raport
    z pustą KPiR, więc asercja o odmowie pada."""
    kod = main(["--config", str(spolka.plik_config), "jpk", "uzgodnij", "--okres", "2027-01"])

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "a nie podatkową księgę przychodów i rozchodów" in wydruk
    assert "Traceback" not in wydruk


def test_vat_kasowy_na_spolce_nie_stoi_za_brama_kpir(
    spolka: inicjacja.WynikZalozenia, capsys: pytest.CaptureFixture[str]
) -> None:
    """Odmowa JPK odsyła spółkę do `podatki vat-kasowy`, więc to polecenie nie może stać za bramką KPiR.
    Przed poprawką brama odmawia kodem 1; po poprawce lista zapłat spółki kończy się kodem 0 i nie wspomina o księdze."""
    kod = main(["--config", str(spolka.plik_config), "podatki", "vat-kasowy", "lista"])

    assert kod == 0
    assert "a nie podatkową księgę przychodów i rozchodów" not in capsys.readouterr().out


def test_sama_grupa_bez_podpolecenia_konczy_sie_bledem_ze_wskazaniem_pomocy(
    spolka: inicjacja.WynikZalozenia, capsys: pytest.CaptureFixture[str]
) -> None:
    """`eliczydlo kpir` bez podpolecenia nic nie robi, więc kod nie może być zerem: skrypt uznałby to za sukces.
    Komunikat wskazuje pomoc, a nie bramę rodzaju ksiąg, bo nie ma polecenia, któremu brama mogłaby odmówić."""
    assert main(["--config", str(spolka.plik_config), "kpir"]) == 1
    wydruk = capsys.readouterr().out
    assert "eliczydlo kpir --help" in wydruk
    assert "a nie podatkową księgę przychodów i rozchodów" not in wydruk


def test_decyzja_vat_na_spolce_zapisuje_raty_z_dokumentu(
    spolka: inicjacja.WynikZalozenia, capsys: pytest.CaptureFixture[str]
) -> None:
    """Decyzja o ratach VAT na spółce: raty 1000,00 + 2000,00 zł dają kwotę decyzji 3000,00 zł.

    Przed zdjęciem bramki ta sama komenda kończyła się odmową KPiR (PIT), a skrzynka przyjmowała
    ten wpis. Asercje idą po wydruku decyzji z usługi, nie po samym kodzie wyjścia."""
    kod = main([
        "--config", str(spolka.plik_config),
        "podatki", "decyzja", "dodaj", "--zobowiazanie", "vat", "--okres", "2027-06",
        "--rodzaj", "podatek", "--data-decyzji", "2027-07-10", "--kwota", "3000.00",
        "--rata", "2027-09-20:1000.00", "--rata", "2027-10-20:2000.00",
    ])
    assert kod == 0
    assert "Zapisano decyzję nr 1: 2 rat." in capsys.readouterr().out

    assert main(["--config", str(spolka.plik_config), "podatki", "decyzja", "lista"]) == 0
    wydruk = capsys.readouterr().out
    assert "kwota 3000" in wydruk
    assert "rata 1: termin 2027-09-20" in wydruk
    assert "rata 2: termin 2027-10-20" in wydruk
    assert "Traceback" not in wydruk


# ---------------------------------------------------------------------
# Literówka w `forma_prawna` — cztery polecenia PO otwarciu bazy
# ---------------------------------------------------------------------
#
# `uslugi.ksiegi_dokumenty
# .prowadzi_ksiegi_handlowe` PODNOSI `KonfiguracjaError`, gdy wartość
# `forma_prawna` jest nieznana — i tak ma być, bo tor księgowy wzięty za
# podmiot, którego formy program nie zna, byłby zgadywaniem tożsamości
# podatnika (reguła twarda 5). Cztery polecenia wołały ją JUŻ PO
# `_otworz_baze`, poza bramą CLI, a `main` łapie każdą odmowę
# (`BladProgramuError`), ale nie zna połączenia, które polecenie otworzyło:
# to zamyka `_odmowa_po_otwarciu_bazy`, a `test_literowka_zamyka_polaczenie_po_odmowie` to mierzy.
#
# Te cztery polecenia nie mogą stać pod bramą: żadne z nich spółce nie
# ODMAWIA, każde liczy jej co innego. Odmowa musi więc paść w nich
# samych, i to jest dokładnie ta jedna gałąź, którą mierzy ten test.

#: Cztery polecenia rozgałęziające się po `prowadzi_ksiegi_handlowe`
#: wewnątrz funkcji polecenia — kolejność jak w `__main__.py`.
_POLECENIA_PO_OTWARCIU_BAZY: tuple[tuple[str, ...], ...] = (
    ("faktury", "niezaksiegowane"),
    ("faktury", "dokoncz-ksiegowanie", "--faktura", "1", "--termin", "2027-03-24"),
    ("rozliczenie", "status", "--okres", "2027-01"),
    ("srodki-trwale", "odpis", "--id", "1", "--miesiac", "2027-01"),
)


@pytest.fixture
def podmiot_z_literowka(tmp_path: Path) -> Path:
    """Podmiot założony procedurą startu, któremu POTEM zepsuto wartość
    `forma_prawna` w `config.toml` — tak, jak zepsułby ją człowiek
    poprawiający plik ręcznie.

    `zaloz_podmiot` literówki nie przepuszcza, więc podmiot powstaje
    poprawny i psuty jest sam plik. Zapis binarny, żeby nie przepisać
    końców linii pliku (`test_konce_linii.py`)."""
    wynik = _podmiot(tmp_path / "literowka", "sp_zoo")
    plik = wynik.plik_config
    tresc = plik.read_bytes()
    zepsuta = tresc.replace(b'forma_prawna = "sp_zoo"', b'forma_prawna = "spzoo"')
    assert zepsuta != tresc, "szablon config.toml zmienił kształt wiersza forma_prawna"
    plik.write_bytes(zepsuta)
    return plik


@pytest.mark.parametrize(
    "polecenie", _POLECENIA_PO_OTWARCIU_BAZY, ids=lambda p: " ".join(p)
)
def test_literowka_w_formie_prawnej_konczy_sie_zdaniem_a_nie_sladem_stosu(
    podmiot_z_literowka: Path,
    polecenie: tuple[str, ...],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Kod 1 i zdanie z drogą wyjścia — bez `Traceback`.

    Wyjątek, który wyszedłby z `main`, byłby awarią programu; to jest
    odpowiedź dla właściciela: wartość w `config.toml` jest nie do
    odczytania i program nie wybiera toru za niego."""
    assert main(["--config", str(podmiot_z_literowka), *polecenie]) == 1

    wydruk = capsys.readouterr().out
    assert "BŁĄD: config.toml [firma] forma_prawna='spzoo' nieznana" in wydruk
    assert "CO ZROBIĆ" in wydruk
    assert "Traceback" not in wydruk


# ---------------------------------------------------------------------
# Granica architektury
# ---------------------------------------------------------------------


def test_moduly_kpir_nie_pytaja_o_rodzaj_ksiegi() -> None:
    """Lustro `test_uslugi_ksiegi_dokumenty
    .test_moduly_domenowe_nie_pytaja_o_forme_prawna` dla drugiej strony
    pary: rozgałęzienie po formie prawnej mieszka w warstwie usług
    (`uslugi.kpir.wymagaj_kpir`) i w dyspozytorze CLI, a `kpir/**` i
    `podatki/**` nie wiedzą o formach prawnych nic.

    Sprawdzane na TEKŚCIE plików, bo to jest granica, którą łamie się
    dopisaniem jednej linii — a wtedy nic się nie czerwieni."""
    from eliczydlo import kpir as pakiet_kpir
    from eliczydlo import podatki as pakiet_podatki

    korzenie = [
        Path(pakiet_kpir.__file__).parent,
        Path(pakiet_podatki.__file__).parent,
    ]
    winne = [
        str(plik)
        for korzen in korzenie
        for plik in korzen.rglob("*.py")
        if "cfg.forma_prawna" in plik.read_text(encoding="utf-8")
        or "rodzaj_ksiegi" in plik.read_text(encoding="utf-8")
    ]
    assert winne == [], (
        "rodzaj księgi rozstrzyga wyłącznie w warstwie usług "
        f"(`uslugi.kpir.wymagaj_kpir`); te pliki pytają o niego same: {winne}"
    )


# ---------------------------------------------------------------------
# Odmowa po otwarciu bazy zamyka połączenie
# ---------------------------------------------------------------------


@pytest.mark.parametrize("polecenie", _POLECENIA_PO_OTWARCIU_BAZY, ids=lambda p: " ".join(p))
def test_literowka_zamyka_polaczenie_po_odmowie(
    podmiot_z_literowka: Path,
    polecenie: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Odmowa po `_otworz_baze` zamyka połączenie, które polecenie już otworzyło.

    Test sam trzyma referencję do połączeń. Bez niej CPython zamknąłby je przy zwalnianiu
    ramki i asercja nic by nie mierzyła. Usunięcie `_odmowa_po_otwarciu_bazy` w jednym
    poleceniu zostawia połączenie otwarte, więc test się czerwieni."""
    from eliczydlo.klienci import sesja

    otwarte: list[sqlite3.Connection] = []
    otworz = sesja.otworz_baze

    def zapamietaj(*args, **kwargs) -> sqlite3.Connection:
        conn = otworz(*args, **kwargs)
        otwarte.append(conn)
        return conn

    monkeypatch.setattr(sesja, "otworz_baze", zapamietaj)

    assert main(["--config", str(podmiot_z_literowka), *polecenie]) == 1
    assert otwarte, "polecenie nie otworzyło bazy, więc nie ma czego zamykać"
    for conn in otwarte:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")


# ---------------------------------------------------------------------
# Zupełność list względem parsera
# ---------------------------------------------------------------------


class _PrzechwyconyParser(Exception):
    """Sygnał z `parse_args`: parser dyspozytora jest zbudowany, `main` nie ma nic więcej robić."""


def _parser_eliczydlo(monkeypatch: pytest.MonkeyPatch) -> argparse.ArgumentParser:
    """Parser z `__main__._uruchom`, przechwycony w `parse_args` przed jakimkolwiek działaniem.

    Podpolecenia czyta się z niego, a nie z ręcznej listy: nowe podpolecenie w parserze musi
    mieć wpis w listach tego pliku, inaczej test czerwieni się."""
    zlapany: list[argparse.ArgumentParser] = []

    def przechwyc(self: argparse.ArgumentParser, args=None, namespace=None):
        zlapany.append(self)
        raise _PrzechwyconyParser()

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", przechwyc)
    with pytest.raises(_PrzechwyconyParser):
        main(["kpir"])
    return zlapany[0]


def _podpolecenia(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    """Podpolecenia parsera (`add_subparsers`). Argparse nie udostępnia ich publicznie."""
    for akcja in parser._actions:  # noqa: SLF001
        if isinstance(akcja, argparse._SubParsersAction):  # noqa: SLF001
            return dict(akcja.choices)
    return {}


def test_brama_kpir_zna_kazde_podpolecenie_z_parsera(monkeypatch: pytest.MonkeyPatch) -> None:
    """Każde podpolecenie `kpir` z parsera ma wpis w `_POLECENIA_KPIR`. Nowe polecenie bez wpisu
    albo wpis po usuniętym poleceniu czerwieni ten test."""
    kpir = _podpolecenia(_parser_eliczydlo(monkeypatch))["kpir"]
    na_liscie = {polecenie[1] for polecenie in _POLECENIA_KPIR if len(polecenie) > 1}
    assert sorted(set(_podpolecenia(kpir)) - na_liscie) == []


def test_brama_ksiegi_zna_kazde_podpolecenie_z_parsera(monkeypatch: pytest.MonkeyPatch) -> None:
    """To samo dla grupy `ksiegi` i `_POLECENIA_KSIEGI`."""
    ksiegi = _podpolecenia(_parser_eliczydlo(monkeypatch))["ksiegi"]
    na_liscie = {polecenie[1] for polecenie in _POLECENIA_KSIEGI if len(polecenie) > 1}
    assert sorted(set(_podpolecenia(ksiegi)) - na_liscie) == []


# ---------------------------------------------------------------------
# Dokończenie księgowania z wiersza poleceń (C167#4)
# ---------------------------------------------------------------------


def test_dokoncz_z_wiersza_polecen_bez_flag_odmawia_komunikatem(
    jdg: inicjacja.WynikZalozenia, capsys: pytest.CaptureFixture[str]
) -> None:
    """Faktura id=999 nie istnieje, więc nie ma czego domykać. Odmowa wraca jako
    komunikat z kodem 1, bez śladu stosu. Przed poprawką wywołanie usługi z
    `gtu=`/`tp=` padało TypeError, zanim usługa sprawdziła faktury."""
    kod = main(["--config", str(jdg.plik_config), "faktury", "dokoncz-ksiegowanie", "--faktura", "999"])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "nie ma niedokończonego księgowania" in wydruk
    assert "Traceback" not in wydruk
