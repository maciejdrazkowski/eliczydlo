"""Środki trwałe z wiersza poleceń.

Wcześniej środki trwałe dało się obsłużyć WYŁĄCZNIE z okna — CLI nie
miało ich wcale, a `kpir.srodki_trwale.przyjmij_srodek_trwaly` było
wołane z GUI wprost, z pominięciem `uslugi/`. Skutek był podwójny:
przyjęcia nie dało się zrobić ani sprawdzić bez okna, a `srodki-trwale.csv`
w katalogu eksportu zostawał nieaktualny aż do najbliższego księgowania.

Te testy jadą przez `main(argv)`, czyli dokładnie tę drogę, którą
uruchamia właściciel — nie przez funkcje domenowe.

Program ma grupę NAJWYŻSZEGO poziomu `srodki-trwale` i zostawia
`kpir srodek-trwaly` aliasem bezterminowo. Testy niżej jadą
więc parami po obu nazwach: alias, który z czasem zaczyna zachowywać się
inaczej niż polecenie właściwe, unieważnia po cichu każdą notatkę
właściciela sprzed zmiany — i to jest dokładnie ta usterka, której para
w parametryzacji nie pozwala przeoczyć."""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kursy import nbp
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import plik_xml_zakupu


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        '[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "1122003017"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _remanent(repo: Path) -> None:
    assert (
        _uruchom(
            repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-07-14",
            "--wartosc", "0", "--spis-pusty",
        )
        == 0
    )


def _wiersze_csv(sciezka: Path) -> list[dict[str, str]]:
    with sciezka.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_pusta_ewidencja_mowi_o_tym_wprost(repo, capsys):
    _remanent(repo)
    assert _uruchom(repo, "kpir", "srodek-trwaly", "lista") == 0
    assert "pusta" in capsys.readouterr().out


def test_przyjecie_trafia_do_ewidencji_i_do_eksportu(repo, capsys):
    """Sedno luki: przyjęcie MUSI od razu odświeżyć `srodki-trwale.csv`,
    bo to on jest śladem commitowanym do repozytorium."""
    _remanent(repo)
    kod = _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Laptop", "--kst", "487", "--data", "2026-08-01",
        "--wartosc", "6000", "--stawka", "0.30",
    )
    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "Przyjęto środek trwały id=1" in wyjscie
    # Przyjęcie nie jest kosztem — właściciel musi to zobaczyć, żeby nie
    # szukał 6000 zł w księdze. Od zdanie mówi „w księdze", a
    # nie „w KPiR": to samo polecenie widzi teraz spółka, która żadnej
    # księgi przychodów i rozchodów nie prowadzi.
    assert "NIE jest wpisem w księdze" in wyjscie

    wiersze = _wiersze_csv(repo / "dane/eksport/srodki-trwale.csv")
    assert [w["nazwa"] for w in wiersze] == ["Laptop"]
    assert wiersze[0]["kst"] == "487"


def test_odpis_trafia_do_ksiegi_i_zmienia_wartosc_netto(repo, capsys):
    _remanent(repo)
    _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Laptop", "--kst", "487", "--data", "2026-08-01",
        "--wartosc", "6000", "--stawka", "0.30",
    )
    capsys.readouterr()

    # Środek przyjęty 2026-08-01, więc pierwszy odpis należy się za
    # WRZESIEŃ — art. 22h ust. 1 pkt 1 ustawy o PIT liczy od pierwszego
    # miesiąca NASTĘPUJĄCEGO po miesiącu wprowadzenia do ewidencji.
    assert _uruchom(repo, "kpir", "srodek-trwaly", "odpis", "--id", "1", "--miesiac", "2026-09") == 0
    assert "kolumna 15" in capsys.readouterr().out

    # 6000 * 0.30 / 12 = 150,00
    kpir = _wiersze_csv(repo / "dane/eksport/kpir-2026.csv")
    odpisy = [w for w in kpir if w["Pozostałe wydatki"] == "150.00"]
    assert len(odpisy) == 1

    assert _uruchom(repo, "kpir", "srodek-trwaly", "lista") == 0
    lista = capsys.readouterr().out
    assert "dotychczasowe odpisy 150,00 zł" in lista
    assert "wartość netto 5850,00 zł" in lista


def test_ujemna_wartosc_jest_odmowa_a_nie_wpisem(repo, capsys):
    _remanent(repo)
    kod = _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Laptop", "--kst", "487", "--data", "2026-08-01",
        "--wartosc", "-1", "--stawka", "0.30",
    )
    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert not (repo / "dane/eksport/srodki-trwale.csv").exists() or not _wiersze_csv(
        repo / "dane/eksport/srodki-trwale.csv"
    )


def test_odpis_za_miesiac_przyjecia_konczy_sie_bledem_bez_tracebacku(repo, capsys):
    _remanent(repo)
    _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Laptop", "--kst", "487", "--data", "2026-08-01",
        "--wartosc", "6000", "--stawka", "0.30",
    )
    capsys.readouterr()

    # Amortyzacja zaczyna się miesiąc po przyjęciu (art. 22h ust. 1 pkt 1),
    # więc odpis za sierpień musi zostać odrzucony — ale jako komunikat i
    # kod wyjścia 1, nie jako ślad stosu wyrzucony właścicielowi na ekran.
    kod = _uruchom(repo, "kpir", "srodek-trwaly", "odpis", "--id", "1", "--miesiac", "2026-08")

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert "poza planem amortyzacji" in wyjscie


def test_zbycie_widac_na_liscie_i_w_eksporcie(repo, capsys):
    _remanent(repo)
    _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Laptop", "--kst", "487", "--data", "2026-08-01",
        "--wartosc", "6000", "--stawka", "0.30",
    )
    assert _uruchom(repo, "kpir", "srodek-trwaly", "odpis", "--id", "1", "--miesiac", "2026-09") == 0
    capsys.readouterr()

    kod = _uruchom(
        repo, "kpir", "srodek-trwaly", "zbycie",
        "--id", "1", "--data", "2026-09-20", "--przyczyna", "S",
        "--dokument", "UM/1/2026", "--przychod", "4000",
    )
    assert kod == 0
    wyjscie = capsys.readouterr().out
    # 6000 - 150 (jeden odpis) = 5850,00 zł wartości niezamortyzowanej.
    assert "5850.00 zł" in wyjscie
    assert "WYŁĄCZONE z podstawy składki zdrowotnej" in wyjscie

    assert _uruchom(repo, "kpir", "srodek-trwaly", "lista") == 0
    lista = capsys.readouterr().out
    # Bez tej linii składnik sprzedany wygląda na liście dokładnie jak
    # składnik nadal w firmie, razem z odpisem miesięcznym.
    assert "ZBYTY 2026-09-20 — S" in lista

    wiersze = _wiersze_csv(repo / "dane/eksport/srodki-trwale.csv")
    assert wiersze[0]["data_zbycia"] == "2026-09-20"
    assert wiersze[0]["przyczyna_zbycia"] == "S"
    assert wiersze[0]["dokument_zbycia"] == "UM/1/2026"


# ---------------------------------------------------------------------
# Grupa `srodki-trwale` i rozgałęzienie odpisu po rodzaju
# księgi
# ---------------------------------------------------------------------

#: Dwie nazwy tej samej drogi. Nowa grupa i alias `kpir srodek-trwaly`
# wołają jeden dyspozytor — parametryzacja jest tego
#: dowodem od strony właściciela, a nie od strony kodu.
_SCIEZKI_GRUPY: tuple[tuple[str, ...], ...] = (
    ("srodki-trwale",),
    ("kpir", "srodek-trwaly"),
)

_START_SPOLKI = date(2027, 1, 1)


def _licz(baza: Path, tabela: str) -> int:
    """Wierszy w tabeli — dowód z bazy, nie z napisu na ekranie
    (reguła twarda 3)."""
    conn = db.polacz(baza)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0])
    finally:
        conn.close()


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Piaskownica spółki: podmiot założony PROCEDURĄ startu, otwarty
    okres obrotowy i zasiany plan kont — minimum, w którym dekret ma
    gdzie powstać. Ręcznie sklejony `config.toml` by tu nie wystarczył:
    gałąź `sp_zoo` szablonu nie ma sekcji `[podatnik]`."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START_SPOLKI,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    assert main([
        "--config", str(plik), "ksiegi", "okres", "otworz", "--nazwa", "2027",
        "--od", "2027-01-01", "--do", "2027-12-31",
    ]) == 0
    main([
        "--config", str(plik), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2027-01-01"])
    assert main([
        "--config", str(plik), "ksiegi", "konto", "zasiej", "--od", "2027-01-01",
    ]) == 0
    return plik


def _przyjmij_i_ustaw_stawke_bilansowa(plik_config: Path, droga: tuple[str, ...]) -> None:
    assert main([
        "--config", str(plik_config), *droga, "przyjmij",
        "--nazwa", "Serwer", "--kst", "491", "--data", "2027-01-15",
        "--wartosc", "12000.00", "--stawka", "0.20",
    ]) == 0
    # Stawka BILANSOWA jest decyzją jednostki, a nie kopią stawki
    # podatkowej — `ksiegi/amortyzacja.py` odmawia jej podstawienia i ma
    # rację (reguła twarda 5). Bez tego kroku odpis spółki nie powstanie.
    assert main([
        "--config", str(plik_config), "ksiegi", "amortyzacja", "stawka",
        "--srodek", "1", "--stawka", "0.20",
    ]) == 0


@pytest.mark.parametrize("droga", _SCIEZKI_GRUPY, ids=lambda d: " ".join(d))
def test_odpis_spolki_daje_dekret_i_zero_wpisow_kpir(
    spolka: Path, droga: tuple[str, ...], capsys
) -> None:
    """Kryterium odbioru wprost: po odpisie spółki `COUNT(*) FROM
    kpir_wpis` MA BYĆ ZERO, a `dekret` — co najmniej jeden.

    Ta pierwsza liczba jest dowodem, którego wcześniej nie było: dawniej
    `kpir srodek-trwaly odpis` (i przycisk „Zaksięguj odpis" w
    oknie) prowadziły do `kpir.srodki_trwale.zaksieguj_odpis`, które
    pisze wprost do `kpir_wpis` — także w bazie spółki, która żadnej
    księgi przychodów i rozchodów nie prowadzi.

    Mutacja, która to czerwieni: cofnięcie rozgałęzienia w
    `__main__._polecenie_srodek_odpis` (bezwarunkowe wołanie gałęzi
    KPiR-owej)."""
    baza = spolka.parent / "dane" / "eliczydlo.db"
    _przyjmij_i_ustaw_stawke_bilansowa(spolka, droga)
    capsys.readouterr()

    kod = main([
        "--config", str(spolka), *droga, "odpis", "--id", "1", "--miesiac", "2027-02",
    ])

    assert kod == 0
    wyjscie = capsys.readouterr().out
    # 12000 * 0,20 / 12 = 200,00 zł miesięcznie.
    assert "200.00" in wyjscie
    assert "Ma 070" in wyjscie
    assert "NIE jest wpisem w KPiR" in wyjscie
    assert "Traceback" not in wyjscie

    assert _licz(baza, "kpir_wpis") == 0
    assert _licz(baza, "dekret") == 1
    assert _licz(baza, "odpis_amortyzacyjny") == 1


@pytest.mark.parametrize("droga", _SCIEZKI_GRUPY, ids=lambda d: " ".join(d))
def test_odpis_spolki_odmowa_zamiast_sladu_stosu(
    spolka: Path, droga: tuple[str, ...], capsys
) -> None:
    """Odpis spółki bez stawki bilansowej kończy się odmową słowami i
    kodem 1, nie śladem stosu: krotka w `__main__._odpis_w_ksiegach`
    łapie klasy dziedziny ksiąg, więc każda odmowa tej grupy dochodzi
    do właściciela jako komunikat. Bez KsiegiError w tej krotce odmowa
    ksiąg ucieka tracebackiem — i to jest usterka, której ten test
    pilnuje."""
    baza = spolka.parent / "dane" / "eliczydlo.db"
    assert main([
        "--config", str(spolka), *droga, "przyjmij",
        "--nazwa", "Serwer", "--kst", "491", "--data", "2027-01-15",
        "--wartosc", "12000.00", "--stawka", "0.20",
    ]) == 0
    capsys.readouterr()

    kod = main([
        "--config", str(spolka), *droga, "odpis", "--id", "1", "--miesiac", "2027-02",
    ])

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD" in wyjscie
    assert "polityką rachunkowości" in wyjscie
    assert "Traceback" not in wyjscie
    assert _licz(baza, "odpis_amortyzacyjny") == 0
    assert _licz(baza, "dekret") == 0


@pytest.mark.parametrize("droga", _SCIEZKI_GRUPY, ids=lambda d: " ".join(d))
def test_odpis_jdg_daje_wpis_kpir_i_zadnego_dekretu(
    repo: Path, droga: tuple[str, ...], capsys
) -> None:
    """Druga połowa pary. Bez niej test spółki dowodziłby wyłącznie
    tego, że „nic się nie dzieje": zero wierszy w `kpir_wpis` daje
    równie dobrze polecenie, które nie robi NICZEGO.

    Mutacja, która to czerwieni: odwrócenie warunku w
    `__main__._polecenie_srodek_odpis` — jednoosobowa działalność
    dostałaby wtedy dekret zamiast wpisu w kolumnie 15."""
    _remanent(repo)
    assert _uruchom(
        repo, *droga, "przyjmij",
        "--nazwa", "Laptop", "--kst", "487", "--data", "2026-08-01",
        "--wartosc", "6000", "--stawka", "0.30",
    ) == 0
    capsys.readouterr()
    baza = repo / "dane/k.db"
    # PRZYROST, nie liczba bezwzględna: remanent początkowy roku jest
    # wpisem KPiR i stoi w bazie, zanim padnie polecenie odpisu.
    wpisy_przed = _licz(baza, "kpir_wpis")

    kod = _uruchom(repo, *droga, "odpis", "--id", "1", "--miesiac", "2026-09")

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "kolumna 15" in wyjscie
    assert "Traceback" not in wyjscie

    assert _licz(baza, "kpir_wpis") == wpisy_przed + 1
    assert _licz(baza, "dekret") == 0


def test_eksport_z_nowej_grupy_odswieza_ten_sam_plik(repo: Path, capsys) -> None:
    """Szóste podpolecenie nowej grupy. Pod `kpir` ten sam eksport stoi
    jako `kpir eksportuj srodki-trwale` i tam zostaje — alias go NIE
    dostaje, bo drugie wejście pod starą nazwą byłoby nową ścieżką, a
    nie zachowaniem starej."""
    _remanent(repo)
    assert _uruchom(
        repo, "srodki-trwale", "przyjmij",
        "--nazwa", "Laptop", "--kst", "487", "--data", "2026-08-01",
        "--wartosc", "6000", "--stawka", "0.30",
    ) == 0
    csv_ewidencji = repo / "dane/eksport/srodki-trwale.csv"
    csv_ewidencji.unlink()
    capsys.readouterr()

    assert _uruchom(repo, "srodki-trwale", "eksportuj") == 0

    assert [w["nazwa"] for w in _wiersze_csv(csv_ewidencji)] == ["Laptop"]
    # Alias nie ma tego podpolecenia — argparse kończy kodem 2, zanim
    # cokolwiek dotknie bazy.
    with pytest.raises(SystemExit):
        _uruchom(repo, "kpir", "srodek-trwaly", "eksportuj")


def test_stawka_bez_podania_idzie_z_wykazu(repo, capsys):
    # KŚT 487 (zespoły komputerowe) ma 30 % w Wykazie; bez --stawka odpis za wrzesień
    # 6000 × 0.30 / 12 = 150,00 zł.
    _remanent(repo)
    assert (
        _uruchom(
            repo, "kpir", "srodek-trwaly", "przyjmij",
            "--nazwa", "Laptop", "--kst", "487", "--data", "2026-08-01", "--wartosc", "6000",
        )
        == 0
    )
    capsys.readouterr()
    assert _uruchom(repo, "kpir", "srodek-trwaly", "odpis", "--id", "1", "--miesiac", "2026-09") == 0
    kpir = _wiersze_csv(repo / "dane/eksport/kpir-2026.csv")
    assert len([w for w in kpir if w["Pozostałe wydatki"] == "150.00"]) == 1


def test_samochod_z_kategoria_ksieguje_koszt_po_limicie(repo, capsys):
    # Samochód 200 000 zł, kategoria c (limit 100 000 zł), stawka 20 %:
    # odpis 3 333,33 zł, koszt w KPiR 3 333,33 × 100 000 / 200 000 = 1 666,67 zł.
    _remanent(repo)
    assert (
        _uruchom(
            repo, "kpir", "srodek-trwaly", "przyjmij",
            "--nazwa", "Samochód", "--kst", "741", "--data", "2026-07-15", "--wartosc", "200000",
            "--stawka", "0.20", "--kategoria-samochodu", "c",
        )
        == 0
    )
    capsys.readouterr()
    assert _uruchom(repo, "kpir", "srodek-trwaly", "odpis", "--id", "1", "--miesiac", "2026-08") == 0
    kpir = _wiersze_csv(repo / "dane/eksport/kpir-2026.csv")
    assert len([w for w in kpir if w["Pozostałe wydatki"] == "1666.67"]) == 1


def test_jednorazowa_bez_potwierdzenia_uprawnienia_jest_odmowa(repo, capsys, monkeypatch):
    # Kurs NBP jest atrapą, jak w teście limitu. Bez niej odmowa pochodziłaby z zablokowanej sieci,
    # a test przeszedłby nawet wtedy, gdy `_sprawdz_metode` nie pilnuje uprawnienia (art. 22k ust. 7).
    def kurs_z_dnia(waluta: str, dzien: date, client=None) -> nbp.WynikKursu:
        return nbp.WynikKursu(waluta=waluta, na_dzien=dzien, kurs=Decimal("4.3770"), tabela="x", data_publikacji=dzien)

    monkeypatch.setattr(nbp, "kurs_dnia", kurs_z_dnia)
    _remanent(repo)
    kod = _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Maszyna", "--kst", "491", "--data", "2026-08-01", "--wartosc", "9000",
        "--metoda", "jednorazowa",
    )
    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD" in wyjscie and "wymaga potwierdzenia uprawnienia" in wyjscie
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0
    finally:
        conn.close()


def test_wnip_stawka_za_wysoka_pokazuje_okres_minimalny(repo, capsys):
    # Art. 22m ust. 1 pkt 4: pozostałe WNiP, minimum 60 miesięcy. Stawka 25 % daje 48 miesięcy.
    _remanent(repo)
    kod = _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Know-how", "--kst", "491", "--data", "2026-08-01",
        "--wartosc", "9000", "--stawka", "0.25", "--rodzaj", "wnip", "--rodzaj-wnip", "pozostale",
    )
    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD" in wyjscie and "60 miesięcy" in wyjscie


def test_wnip_bez_rodzaju_mowi_co_podac(repo, capsys):
    _remanent(repo)
    kod = _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Know-how", "--kst", "491", "--data", "2026-08-01",
        "--wartosc", "9000", "--stawka", "0.20", "--rodzaj", "wnip",
    )
    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD" in wyjscie and "Podaj rodzaj: licencja_program" in wyjscie


def test_uzywana_licencja_na_programy_przyjeta_zamiast_odmowy_cli(repo, capsys):
    # Art. 22m ust. 1 pkt 1: licencja na programy 24 miesiące. 50 % × 24 = 12, dopuszczalne.
    _remanent(repo)
    kod = _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Licencja", "--kst", "491", "--data", "2026-08-01",
        "--wartosc", "9000", "--stawka", "0.50", "--uzywany",
        "--rodzaj", "wnip", "--rodzaj-wnip", "licencja_program",
    )
    assert kod == 0
    assert "Przyjęto środek trwały id=1" in capsys.readouterr().out


def test_jednorazowy_limit_50_000_euro_po_kursie_nbp_w_cli(repo, capsys, monkeypatch):
    # Kurs 4,3770 z pierwszego dnia roboczego października 2025 (art. 22k ust. 12).
    # 50 000 euro × 4,3770 = 218 850 zł, zaokrąglone do 1000 zł: 219 000 zł.
    def kurs_z_dnia(waluta: str, dzien: date, client=None) -> nbp.WynikKursu:
        assert dzien == date(2025, 10, 1)
        return nbp.WynikKursu(waluta=waluta, na_dzien=dzien, kurs=Decimal("4.3770"), tabela="x", data_publikacji=dzien)

    monkeypatch.setattr(nbp, "kurs_dnia", kurs_z_dnia)
    _remanent(repo)
    przyjecie = [
        "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Maszyna", "--kst", "487", "--data", "2026-08-01",
        "--metoda", "jednorazowa", "--potwierdzam-uprawnienie-jednorazowe",
    ]
    assert _uruchom(repo, *przyjecie, "--wartosc", "120000") == 0
    capsys.readouterr()
    assert _uruchom(repo, *przyjecie, "--wartosc", "110000") == 1
    wyjscie = capsys.readouterr().out
    # Suma 120 000 + 110 000 = 230 000 zł > 219 000 zł.
    assert "BŁĄD" in wyjscie and "219000" in wyjscie


@pytest.mark.parametrize("grupa", _SCIEZKI_GRUPY)
def test_wpisy_zbycia_podaja_id_dla_przychod_z_wpisu(repo, capsys, grupa):
    # Ręcznie: faktura sprzedaży FV/2026/4 za 3 000,00 zł netto, zaksięgowana w sierpniu 2026 z
    # numerem faktury z programu (`zrodlo_id`). Lista pokazuje ją z przychodem 3 000,00 zł do
    # wyłączenia, a id z listy to wartość dla `zbycie --przychod-z-wpisu`.
    _remanent(repo)
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        faktura_id = db.wymagany_lastrowid(
            conn.execute(
                "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, "
                "sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, status) "
                "VALUES ('FV/2026/4', 2026, 4, '2026-08-20', '2026-08-20', '1122003017', '1234567890', "
                "'Nabywca sp. z o.o.', 'ul. Testowa 1', 'vat', '3000.00', '690.00', '3690.00', 'przyjeta')"
            )
        )
        conn.commit()
        wpis = kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac="2026-08",
            data_zdarzenia=date(2026, 8, 20),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1234567890",
            nazwa_kontrahenta="Nabywca sp. z o.o.",
            opis="Faktura FV/2026/4",
            kwota_netto=Decimal("3000"),
            nip_pracodawcow=[],
            zrodlo_id=faktura_id,
        )
    finally:
        conn.close()
    capsys.readouterr()

    assert _uruchom(repo, *grupa, "wpisy-zbycia") == 0

    wyjscie = capsys.readouterr().out
    assert f"[{wpis}] 2026-08  FV/2026/4  faktura z programu  Faktura FV/2026/4" in wyjscie
    assert "dostępne 3000,00 zł" in wyjscie


def test_drogi_samochod_bez_kategorii_nie_wchodzi_do_ewidencji(repo, capsys):
    # 200 000 zł to więcej niż najniższy limit 100 000 zł, a kategorii nie da się dopisać po przyjęciu.
    _remanent(repo)
    kod = _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Samochód", "--kst", "741", "--data", "2026-07-15", "--wartosc", "200000", "--stawka", "0.20",
    )
    assert kod == 1
    assert "Podaj kategorię samochodu" in capsys.readouterr().out


def test_odpis_bez_kategorii_podaje_polecenie_uzupelnienia_a_po_nim_odpis_idzie_z_limitem(repo, capsys):
    # Ręcznie: 200 000 zł, 20 %: odpis miesięczny 200 000 × 20 % / 12 = 3 333,33 zł. Od 1.01.2026 lit. c ma 100 000 zł,
    # udział 100 000 / 200 000 = 0,5, koszt w KPiR 3 333,33 × 0,5 = 1 666,665 → 1 666,67 zł.
    _remanent(repo)
    assert (
        _uruchom(
            repo, "kpir", "srodek-trwaly", "przyjmij",
            "--nazwa", "Samochód", "--kst", "741", "--data", "2026-07-15", "--wartosc", "200000",
            "--stawka", "0.20", "--kategoria-samochodu", "c",
        )
        == 0
    )
    capsys.readouterr()
    # Wpis z 0.1.0 nie ma kategorii, a przyjęcie z kategorią już go nie zapisze bez niej, więc NULL ustawia się wprost w bazie.
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        conn.execute("UPDATE srodek_trwaly SET kategoria_samochodu = NULL WHERE id = 1")
        conn.commit()
    finally:
        conn.close()

    assert _uruchom(repo, "srodki-trwale", "odpis", "--id", "1", "--miesiac", "2026-08") == 1
    assert (
        "srodki-trwale uzupelnij --id 1 --kategoria-samochodu <a|b|c> --rok-eksportu 2026"
        in capsys.readouterr().out
    )

    assert (
        _uruchom(
            repo, "srodki-trwale", "uzupelnij", "--id", "1", "--kategoria-samochodu", "c", "--rok-eksportu", "2026"
        )
        == 0
    )
    assert "Uzupełniono dane środka trwałego id=1." in capsys.readouterr().out

    assert _uruchom(repo, "srodki-trwale", "odpis", "--id", "1", "--miesiac", "2026-08") == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        kol15 = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis ORDER BY id DESC LIMIT 1").fetchone()[0]
    finally:
        conn.close()
    assert Decimal(kol15) == Decimal("1666.67")


def test_pomoc_calego_programu_sie_buduje():
    # Pomoc argparse jest formatowana operatorem `%`, a parser buduje się w całości przy każdym wywołaniu.
    # Pojedynczy `%` w jakimkolwiek tekście pomocy zrywa budowę, więc każde polecenie kończy się wyjątkiem,
    # a nie tylko to, którego pomoc jest zepsuta. Test pada przed poprawką i przechodzi po niej.
    with pytest.raises(SystemExit) as koniec:
        main(["--help"])
    assert koniec.value.code == 0


def test_pomoc_potwierdzenia_placowki_podaje_procent_wykazu(repo, capsys):
    # Przed poprawką `%` w „2,5 %)” był niepoprawnym znakiem formatu i przy budowie parsera
    # wyjątek. Po poprawce tekst pokazuje procent, a stawka 0.025 jest podana jako liczba w poleceniu.
    with pytest.raises(SystemExit) as koniec:
        _uruchom(repo, "kpir", "srodek-trwaly", "przyjmij", "--help")
    assert koniec.value.code == 0
    tekst = " ".join(capsys.readouterr().out.split())
    assert "Wykaz 2,5 %): potwierdzam" in tekst
    assert "0.025 podanej wprost" in tekst
    assert "--potwierdzam-placowke" in tekst


def test_wiersz_110_bez_potwierdzenia_odmawia_odpisu_a_uzupelnij_go_zdejmuje(repo, capsys):
    # Wiersz sprzed migracji 0351: przyjęty pod 491, potem symbol zmieniony na 110 w bazie. Bez potwierdzenia
    # odpis nie wchodzi do KPiR, a komunikat podaje polecenie, które potwierdzenie składa.
    _remanent(repo)
    assert _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Placówka", "--kst", "491", "--data", "2026-07-15", "--wartosc", "500000", "--stawka", "0.025",
    ) == 0
    capsys.readouterr()
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        conn.execute("UPDATE srodek_trwaly SET kst = '110' WHERE id = 1")
        conn.commit()
    finally:
        conn.close()

    assert _uruchom(repo, "kpir", "srodek-trwaly", "odpis", "--id", "1", "--miesiac", "2026-08") == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD" in wyjscie and "--potwierdzam-placowke" in wyjscie

    assert _uruchom(
        repo, "srodki-trwale", "uzupelnij", "--id", "1", "--rok-eksportu", "2026", "--potwierdzam-placowke",
    ) == 0
    capsys.readouterr()

    # Ręcznie: 500 000 zł × 2,5 % = 12 500,00 zł rocznie, 1 041,67 zł miesięcznie.
    assert _uruchom(repo, "kpir", "srodek-trwaly", "odpis", "--id", "1", "--miesiac", "2026-08") == 0
    kpir = _wiersze_csv(repo / "dane/eksport/kpir-2026.csv")
    assert [w for w in kpir if w["Pozostałe wydatki"] == "1041.67"]


def _zakup_srodek_zaksiegowany_w_kpir(repo: Path, *, netto: str, vat: str) -> int:
    """Zakup z KSeF z flagą środka, zaksięgowany poleceniem `kpir zaksieguj zakup` w 08.2026. Faktura trafia do bazy
    wprost, bo w tym teście nie ma źródła z KSeF; księgowanie i rejestr VAT idą już przez CLI."""
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        oznacz_podmiot(conn)
        cur = conn.execute(
            """
            INSERT INTO faktura_zakupu (
                nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
                data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
                netto, vat, brutto, waluta, sciezka_xml, zrodlo, status_walidacji_xsd
            ) VALUES ('SRT-1', 'FV/SRT-1', '1112223344', 'Dostawca Testowy', '1122003017',
                      '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                      ?, ?, ?, 'PLN', 'zakup.xml', 'ksef', 'ok')
            """,
            (netto, vat, str(Decimal(netto) + Decimal(vat))),
        )
        faktura_id = db.wymagany_lastrowid(cur)
        conn.execute(
            "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
            (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
        )
        conn.commit()
    finally:
        conn.close()
    assert _uruchom(
        repo, "kpir", "zaksieguj", "zakup", "--faktura-id", str(faktura_id), "--miesiac", "2026-08",
        "--kolumna", "15", "--odliczenie", "pelne", "--srodek-trwaly",
    ) == 0
    return faktura_id


def test_nie_srodek_powyzej_progu_mowi_ile_koszt_wynosi_zero(repo, capsys):
    # Zakup 15 000,00 zł netto z flagą środka, pełne odliczenie VAT 3 450,00 zł. Powyżej progu 10 000 zł koszt w KPiR
    # idzie odpisami, więc w kol. 12 do 15 zostaje zero. Koszt, którego program nie dopisze: 15 000,00 zł + 0,00 zł
    # VAT nieodliczony = 15 000,00 zł.
    _remanent(repo)
    faktura_id = _zakup_srodek_zaksiegowany_w_kpir(repo, netto="15000.00", vat="3450.00")
    capsys.readouterr()

    assert _uruchom(
        repo, "kpir", "srodek-trwaly", "nie-srodek", "--faktura-id", str(faktura_id),
        "--uzasadnienie", "materiał zużyty w produkcji",
    ) == 0
    wyjscie = capsys.readouterr().out
    assert "15000" in wyjscie
    assert "0 zł" in wyjscie


def test_nie_srodek_do_10000_zostawia_koszt_bez_zmian(repo, capsys):
    # Zakup 10 000,00 zł netto z flagą środka: poniżej progu koszt idzie do KPiR w całości, więc nic nie zostaje do
    # dopisania i komunikat mówi, że koszt się nie zmienia.
    _remanent(repo)
    faktura_id = _zakup_srodek_zaksiegowany_w_kpir(repo, netto="10000.00", vat="2300.00")
    capsys.readouterr()

    assert _uruchom(
        repo, "kpir", "srodek-trwaly", "nie-srodek", "--faktura-id", str(faktura_id),
        "--uzasadnienie", "materiał zużyty w produkcji",
    ) == 0
    assert "koszt w KPiR bez zmian" in capsys.readouterr().out
