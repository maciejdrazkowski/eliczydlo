"""`jpk podglad` i `jpk podglad-upo` z wiersza poleceń — podgląd z samego
pliku z kontrolą P_ wobec K_ i czytelne UPO.

Wzorce: fixture `repo` jak w `test_cli_jpk_st.py`, zasilenie rejestrów jak
w `test_jpk_podglad.py` (te same pomocniki, dane fikcyjne), kod wyjścia
jako odpowiedź (0 zgodne, 1 rozbieżności albo odmowa) — tak jak
przy `jpk uzgodnij`."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db, dziennik
from eliczydlo.rejestr_vat import model as rv
from tests.conftest import NIP_TESTOWY, XSD_DIR, oznacz_profil_vat
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu

_OKRES = "2026-10"
_NS = "http://crd.gov.pl/wzor/2025/12/19/14090/"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n'
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\nxsd = "' + XSD_DIR.as_posix() + '"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _polacz(repo: Path) -> sqlite3.Connection:
    # Baza może jeszcze nie istnieć (pierwsze uruchomienie main() tworzy ją
    # dopiero przy starcie programu): migracja idzie wprost, jak w fixture
    # `conn` innych testów.
    polaczenie = db.polacz(repo / "dane" / "k.db")
    db.migruj(polaczenie)
    polaczenie.row_factory = sqlite3.Row
    return polaczenie


def _zasiej_i_wygeneruj(repo: Path) -> Path:
    """Sprzedaż i zakup za październik 2026, potem `jpk v7m --okres 2026-10`
    uruchomione JAK UŻYTKOWNIK, przez CLI: wiersz `jpk_v7m_deklaracja` i plik
    w `biezace/` powstają z tej samej drogi, którą podgląd potem czyta.
    Rachunek ręczny: sprzedaż 10 000 @ 23% = 2 300 VAT, zwolniona 5 000,
    zakup 1 000 z 230 VAT → P_10 = 5000, P_19 = 10000, P_20 = 2300,
    P_37 = 15000, P_38 = 2300, P_42 = 1000, P_43 = 230, P_48 = 230,
    P_51 = 2070."""
    polaczenie = _polacz(repo)
    # Metoda JPK z profilu (art. 99 ust. 2 i 3): generacja za październik wymaga wiersza.
    oznacz_profil_vat(polaczenie)
    f_sprzedaz = _dodaj_fakture_sprzedazy(
        polaczenie,
        numer="FV/2026/1",
        data="2026-10-05",
        pozycje=(("23", "10000.00", "2300.00"),),
    )
    f_zwolniona = _dodaj_fakture_sprzedazy(
        polaczenie,
        numer="FV/2026/2",
        data="2026-10-06",
        pozycje=(("zw", "5000.00", "0.00"),),
    )
    f_zakup = _dodaj_fakture_zakupu(
        polaczenie, netto="1000.00", vat="230.00", data="2026-10-10"
    )
    rv.zasilanie_sprzedaz(polaczenie, f_sprzedaz)
    rv.zasilanie_sprzedaz(polaczenie, f_zwolniona)
    rv.zasilanie_zakup(polaczenie, f_zakup, prawo_do_odliczenia="pelne")
    polaczenie.close()
    # Firma od 14.07.2026 nie ma w programie deklaracji za wrzesień, więc P_39 października wpisuje człowiek (zero).
    assert _uruchom(repo, "jpk", "nadwyzka-otwarcia", "--okres", _OKRES, "--kwota", "0") == 0
    assert _uruchom(repo, "jpk", "v7m", "--okres", _OKRES) == 0
    wiersz = _polacz(repo).execute(
        "SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", (_OKRES,)
    ).fetchone()
    assert wiersz is not None
    return Path(wiersz["sciezka_xml"])

# Plik ręczny z JEDNĄ złą liczbą: P_38 = 9999, choć suma pól P_ i ewidencja
# dają 2300. Reszta zgodna (rachunek jak przy `_zasiej_i_wygeneruj`), więc
# rozbieżność ma wskazać dokładnie P_38.
_ZLE_POLA = """<?xml version="1.0" encoding="UTF-8"?>
<JPK xmlns="{ns}">
  <Naglowek>
    <KodFormularza kodSystemowy="JPK_V7M (3)" wersjaSchemy="1-0E">JPK_VAT</KodFormularza>
    <WariantFormularza>3</WariantFormularza>
    <DataWytworzeniaJPK>2026-11-20T08:00:00Z</DataWytworzeniaJPK>
    <NazwaSystemu>Eliczydlo</NazwaSystemu>
    <CelZlozenia poz="P_7">1</CelZlozenia>
    <KodUrzedu>0202</KodUrzedu>
    <Rok>2026</Rok>
    <Miesiac>10</Miesiac>
  </Naglowek>
  <Podmiot1 rola="Podatnik">
    <OsobaFizyczna>
      <NIP>1122003017</NIP>
      <ImiePierwsze>Jan</ImiePierwsze>
      <Nazwisko>Kowalski</Nazwisko>
      <DataUrodzenia>1990-01-01</DataUrodzenia>
      <Email>test@example.com</Email>
    </OsobaFizyczna>
  </Podmiot1>
  <Deklaracja>
    <Naglowek>
      <KodFormularzaDekl kodSystemowy="VAT-7 (23)" kodPodatku="VAT" rodzajZobowiazania="Z" wersjaSchemy="1-0E">VAT-7</KodFormularzaDekl>
      <WariantFormularzaDekl>23</WariantFormularzaDekl>
    </Naglowek>
    <PozycjeSzczegolowe>
      <P_10>5000</P_10>
      <P_19>10000</P_19>
      <P_20>2300</P_20>
      <P_37>15000</P_37>
      <P_38>9999</P_38>
    </PozycjeSzczegolowe>
    <Pouczenia>1</Pouczenia>
  </Deklaracja>
  <Ewidencja>
    <SprzedazWiersz>
      <LpSprzedazy>1</LpSprzedazy>
      <K_19>10000.00</K_19>
      <K_20>2300.00</K_20>
    </SprzedazWiersz>
    <SprzedazWiersz>
      <LpSprzedazy>2</LpSprzedazy>
      <K_10>5000.00</K_10>
    </SprzedazWiersz>
    <SprzedazCtrl>
      <LiczbaWierszySprzedazy>2</LiczbaWierszySprzedazy>
      <PodatekNalezny>2300.00</PodatekNalezny>
    </SprzedazCtrl>
    <ZakupWiersz>
      <LpZakupu>1</LpZakupu>
      <K_42>1000.00</K_42>
      <K_43>230.00</K_43>
    </ZakupWiersz>
    <ZakupCtrl>
      <LiczbaWierszyZakupow>1</LiczbaWierszyZakupow>
      <PodatekNaliczony>230.00</PodatekNaliczony>
    </ZakupCtrl>
  </Ewidencja>
</JPK>
""".encode().replace(b"{ns}", _NS.encode())


_UPO = """<?xml version="1.0" encoding="UTF-8"?>
<upo:Potwierdzenie xmlns:upo="http://upo.schematy.mf.gov.pl/2026/01/01/jez/">
  <upo:NazwaPodmiotuPrzyjmujacego>Dowolny Urząd Skarbowy</upo:NazwaPodmiotuPrzyjmujacego>
  <upo:NumerReferencyjny>ABCD1234567890EFGH234567890IJKL</upo:NumerReferencyjny>
  <upo:DataWplyniecia>2026-11-21T09:30:00+01:00</upo:DataWplyniecia>
  <upo:SkrotDokumentu>SKROT-DOKUMENTU</upo:SkrotDokumentu>
  <upo:SkrotZlozonejStruktury>SKROT-STRUKTURY</upo:SkrotZlozonejStruktury>
  <upo:NazwaStrukturyLogicznej>JPK_V7M(3)</upo:NazwaStrukturyLogicznej>
  <upo:NIP1>1122003017</upo:NIP1>
  <upo:KodUrzedu>0202</upo:KodUrzedu>
  <upo:StempelCzasu>2026-11-21T09:30:01+01:00</upo:StempelCzasu>
</upo:Potwierdzenie>
""".encode()


def test_podglad_wygenerowanego_jest_zgodny_i_czytelny(repo, capsys):
    _zasiej_i_wygeneruj(repo)
    kod = _uruchom(repo, "jpk", "podglad", "--okres", _OKRES)
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "Kontrola: sprawdzone pola P_ i sumy kontrolne zgadzają się z ewidencją." in wyjscie
    assert "P_51" in wyjscie and "2070" in wyjscie
    assert "P_19" in wyjscie


def test_podglad_zla_suma_w_pliku_konczy_sie_jedynka(repo, capsys):
    plik = repo / "cudzy-jpk.xml"
    plik.write_bytes(_ZLE_POLA)
    kod = _uruchom(repo, "jpk", "podglad", "--plik", str(plik))
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "P_38" in wyjscie
    assert "2300" in wyjscie


def test_podglad_bez_okresu_i_pliku_odmawia(repo, capsys):
    kod = _uruchom(repo, "jpk", "podglad")
    przechwycone = capsys.readouterr()
    assert kod == 1
    assert "--okres" in przechwycone.err
    assert "--plik" in przechwycone.err


def test_podglad_upo_testowego_tylko_na_jawne_srodowisko(repo, capsys):
    """UPO z bramki testowej MF nie jest złożeniem: zwykły podgląd go nie
    pokazuje, a `--srodowisko test` pokazuje z napisem o braku mocy złożenia."""
    _zasiej_i_wygeneruj(repo)
    plik = repo / "upo-test.xml"
    plik.write_bytes(_UPO)
    polaczenie = _polacz(repo)
    polaczenie.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, "
        "numer_referencyjny, upo_ref, sciezka_upo) "
        "VALUES (?, 'dane_autoryzujace', 'test', 'przetworzone', "
        "'ABCD1234567890EFGH234567890IJKL', 'UPO-1', ?)",
        (_OKRES, str(plik)),
    )
    polaczenie.commit()
    polaczenie.close()

    assert _uruchom(repo, "jpk", "podglad-upo", "--okres", _OKRES) == 1
    assert "nie ma jeszcze UPO" in capsys.readouterr().out

    assert _uruchom(repo, "jpk", "podglad-upo", "--okres", _OKRES, "--srodowisko", "test") == 0
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("Środowisko TEST, bez mocy złożenia")
    assert "ABCD1234567890EFGH234567890IJKL" in wyjscie


def test_podglad_okresu_bez_wygenerowanego_pliku_odmawia(repo, capsys):
    # Profil miesięczny rozstrzyga metodę, więc CLI dochodzi do odmowy o braku pliku, a nie do
    # odmowy „z profilu nie da się ustalić metody” (ta przeszłaby ten test bez sprawdzenia pliku).
    polaczenie = _polacz(repo)
    oznacz_profil_vat(polaczenie)
    polaczenie.close()
    kod = _uruchom(repo, "jpk", "podglad", "--okres", "2026-12")
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wyjscie
    assert "nie ma wygenerowanego JPK_V7M" in wyjscie
    assert "2026-12" in wyjscie


def test_podglad_wygenerowanego_bez_pliku_na_dysku_odmawia(repo, capsys):
    _zasiej_i_wygeneruj(repo)
    polaczenie = _polacz(repo)
    sciezka = Path(
        polaczenie.execute("SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", (_OKRES,)).fetchone()[0]
    )
    polaczenie.close()
    sciezka.unlink()
    kod = _uruchom(repo, "jpk", "podglad", "--okres", _OKRES)
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wyjscie
    assert "nie jest na dysku" in wyjscie
    assert "jpk v7m --okres 2026-10" in wyjscie


def test_podglad_upo_z_pliku(repo, capsys):
    plik = repo / "upo.xml"
    plik.write_bytes(_UPO)
    kod = _uruchom(repo, "jpk", "podglad-upo", "--plik", str(plik))
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "ABCD1234567890EFGH234567890IJKL" in wyjscie
    assert "SKROT-DOKUMENTU" in wyjscie


def test_podglad_upo_okresu_bez_wysylki_ma_jedynke(repo, capsys):
    _zasiej_i_wygeneruj(repo)
    kod = _uruchom(repo, "jpk", "podglad-upo", "--okres", _OKRES)
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "nie ma jeszcze UPO" in wyjscie


def test_podglad_okresu_od_dnia_rozpoczecia_bierze_metode_z_profilu(repo, capsys):
    """Działalność od 14.07.2026 (fixture). Za lipiec profil obejmuje dni czynne, więc metoda jest znana tak jak
    przy `jpk v7m`. Przed poprawką CLI liczył metodę od `date.min` i za ten miesiąc odmawiał („nie da się ustalić”)."""
    polaczenie = _polacz(repo)
    oznacz_profil_vat(polaczenie)
    sprzedaz = _dodaj_fakture_sprzedazy(
        polaczenie, numer="FV/2026/7", data="2026-07-20", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(polaczenie, sprzedaz)
    polaczenie.close()
    assert _uruchom(repo, "jpk", "v7m", "--okres", "2026-07") == 0
    kod = _uruchom(repo, "jpk", "podglad", "--okres", "2026-07")
    wyjscie = capsys.readouterr().out
    assert "nie da się ustalić" not in wyjscie
    assert "Kontrola: sprawdzone pola P_ i sumy kontrolne zgadzają się z ewidencją." in wyjscie
    assert kod == 0


def test_podglad_zly_miesiac_odmawia_zwyklym_komunikatem(repo, capsys):
    kod = _uruchom(repo, "jpk", "podglad", "--okres", "2026-13")
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "nie jest miesiącem w zapisie RRRR-MM" in wyjscie


def test_podglad_nie_jest_zdarzeniem(repo: Path):
    """Podgląd czyta plik i bazy, niczego nie zapisuje: dziennik zdarzeń ma
    dokładnie tyle wpisów, ile zostawiło samo wygenerowanie pliku."""
    _zasiej_i_wygeneruj(repo)
    polaczenie = _polacz(repo)
    przed = polaczenie.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    polaczenie.close()
    assert _uruchom(repo, "jpk", "podglad", "--okres", _OKRES) == 0
    polaczenie = _polacz(repo)
    po = polaczenie.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    polaczenie.close()
    assert po == przed


@pytest.mark.parametrize("polecenie", ["podglad", "podglad-upo"])
def test_podglad_brakujacego_pliku_podaje_sciezke_bez_sladu_stosu(repo, capsys, polecenie):
    """Literówka w `--plik` to zdanie „BŁĄD:” z nazwą pliku i kod 1. Przed poprawką
    `FileNotFoundError` wychodził z `main()` jako wyjątek, a test padał na nim, nie na kodzie."""
    sciezka = repo / "brak.xml"
    assert _uruchom(repo, "jpk", polecenie, "--plik", str(sciezka)) == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD:" in wyjscie
    assert "brak.xml" in wyjscie
