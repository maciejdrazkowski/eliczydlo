"""Test — `podatki.urzedy` ma sens tylko wtedy, gdy ktoś go woła
(ten sam kształt defektu co `nierozstrzygniete_duplikaty_okresu` z
kompletem testów i bez wołającego). Płatności mają odbiorcę dopiero
wtedy, gdy `platnosci_miesiaca` faktycznie go pokazuje — więc DOWÓD
IDZIE OD STRONY `platnosci_miesiaca`,
NIE OD STRONY `urzedy.znajdz` (ta ma już własne testy w
`tests/test_podatki_urzedy.py` — powtarzanie ich tutaj nie chroniłoby
przed niczym).

Trzy stany `cfg.kod_urzedu_skarbowego`, nie dwa:

1. kod z wykazu -> `odbiorca` niesie prawdziwą nazwę urzędu,
2. kod spoza (celowo niepełnego) wykazu -> `odbiorca` niesie komunikat
   o braku, NIGDY pusty string i NIGDY wyjątek,
3. `config.toml [jpk] kod_urzedu_skarbowego` PUSTE (`Konfiguracja
   .kod_urzedu_skarbowego` rzuca `KonfiguracjaError`) -> `odbiorca`
   niesie komunikat o BRAKU KONFIGURACJI — inny tekst niż (2), bo to
   inny fakt: nic nie wpisano, a nie „wpisano coś, czego wykaz nie zna".
   To jest stan PRAWDZIWEGO `config.toml` repozytorium dziś (`[jpk]
   kod_urzedu_skarbowego = ""`) — czyli ścieżka, którą właściciel
   faktycznie trafi jako pierwszą, nie przypadek brzegowy."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config as core_config, db
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import okres_dzialalnosci as uslugi_okres
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.stare_fikstury import NIP_TESTOWY, oznacz_profil_vat, zasiej_zbieg_tytulow

OKRES = "2026-08"


def _cfg_conn(
    tmp_path: Path,
    *,
    kod_urzedu_skarbowego: str | None,
    z_profilem: bool = True,
    data_zakonczenia: str | None = None,
) -> tuple[core_config.Konfiguracja, sqlite3.Connection]:
    """Ta sama konstrukcja co `test_uslugi_rozliczenie_procesy.py::cfg_conn`
    (config.toml prawdziwie wczytany przez `core.config.wczytaj`, nie
    obiekt sklejony ręcznie) — TU jako funkcja, nie fixture, bo każdy
    test tego pliku potrzebuje INNEJ wartości `kod_urzedu_skarbowego`
    (w tym: linii CAŁKOWICIE nieobecnej w pliku, żeby odtworzyć
    dokładnie ten stan, jaki ma dziś prawdziwy `config.toml`)."""
    (tmp_path / "dane").mkdir()
    linia_kodu = (
        f'kod_urzedu_skarbowego = "{kod_urzedu_skarbowego}"\n'
        if kod_urzedu_skarbowego is not None
        else 'kod_urzedu_skarbowego = ""\n'
    )
    linia_zakonczenia = f"data_zakonczenia = {data_zakonczenia}\n" if data_zakonczenia is not None else ""
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        f"[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n{linia_zakonczenia}status_vat = 'czynny'\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        f"[jpk]\n{linia_kodu}",
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    zasiej_zbieg_tytulow(conn)
    # Odbiorca urzędu bierze kod z profilu. Bez profilu PIT to odmowa bez odbiorcy, a VAT (kwota nieznana,
    # bo metody nie ma) niesie odbiorcę z `config.toml`: nazwę z wykazu, komunikat o braku w wykazie albo
    # komunikat o braku konfiguracji. `z_profilem=False` zostawia config bez profilu.
    if kod_urzedu_skarbowego is not None and z_profilem:
        oznacz_profil_vat(conn, kod_urzedu_skarbowego=kod_urzedu_skarbowego)
    return cfg, conn


def test_odbiorca_z_profilu_niesie_nazwe_i_adres(tmp_path: Path):
    """Odbiorca PIT i VAT to urząd z profilu (nazwa i adres), a składka ić do ZUS."""
    cfg, conn = _cfg_conn(tmp_path, kod_urzedu_skarbowego="0202")
    try:
        wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES)
        pit, skladka, vat = wynik.pozycje

        assert pit.odbiorca == "Urząd Skarbowy Testowy, ul. Testowa 1, 00-001 Warszawa"
        assert vat.odbiorca == "Urząd Skarbowy Testowy, ul. Testowa 1, 00-001 Warszawa"
        # Składka idzie do ZUS, nie do urzędu skarbowego — jej nie dotyczy.
        assert skladka.odbiorca == ""
    finally:
        conn.close()


def test_krok_6_po_zakonczeniu_pit_i_skladka_nie_sa_pozycjami_a_vat_zostaje(tmp_path: Path):
    """Działalność kończy się 31.07.2026, więc za sierpień nie ma PIT ani składki. Krok 6 nie ma ich pozycji,
    a zdanie „Nie dotyczy” idzie do informacji. VAT zostaje w pozycjach i w sumie. Wcześniej odmowa
    `dane_zaliczki` przerywała całe `platnosci_miesiaca`."""
    cfg, conn = _cfg_conn(tmp_path, kod_urzedu_skarbowego="0202", data_zakonczenia="2026-07-31")
    try:
        wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES)

        rodzaje = [p.rodzaj for p in wynik.pozycje]
        assert wplaty.RODZAJ_ZALICZKA_PIT not in rodzaje
        assert wplaty.RODZAJ_SKLADKA_ZDROWOTNA not in rodzaje
        assert "vat" in rodzaje
        assert wynik.informacje[0] == uslugi_okres.tekst_po_zakonczeniu(date(2026, 7, 31), OKRES)
        vat = next(p for p in wynik.pozycje if p.rodzaj == "vat")
        assert wynik.razem == vat.kwota
    finally:
        conn.close()


def test_kod_pusty_niesie_komunikat_o_braku_profilu_zamiast_wyjatku(
    tmp_path: Path,
):
    """Bez profilu (a więc bez kodu urzędu) `platnosci_miesiaca` nie rzuca
    wyjątkiem, tylko podaje pozycję PIT jako odmowę z powodem w nazwie.
    Odmowa nie ma odbiorcy, bo nie ma kwoty do przelania."""
    cfg, conn = _cfg_conn(tmp_path, kod_urzedu_skarbowego=None)
    try:
        wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES)
        pit, _skladka, _vat = wynik.pozycje

        assert "Żaden profil podatkowy" in pit.nazwa
        assert pit.odbiorca == ""
    finally:
        conn.close()


def test_kod_pusty_faktycznie_rzuca_konfiguracjaerror_z_wlasciwosci(tmp_path: Path):
    """Kontrola założenia: `Konfiguracja.kod_urzedu_skarbowego` rzuca
    `KonfiguracjaError` dla pustego pola — jeśli kiedyś przestanie, ten
    test czerwienieje pierwszy i mówi dlaczego, zanim ktokolwiek zacznie
    się zastanawiać, czemu `platnosci_miesiaca` mówi „brak w wykazie"
    zamiast „brak konfiguracji" dla świeżo zainstalowanego programu."""
    cfg, conn = _cfg_conn(tmp_path, kod_urzedu_skarbowego=None)
    try:
        with pytest.raises(KonfiguracjaError):
            cfg.kod_urzedu_skarbowego
    finally:
        conn.close()


def test_brak_profilu_kod_z_wykazu_w_configu_daje_vat_nazwe_urzedu(tmp_path: Path):
    """Stan 1 bez profilu: kod 0202 z `config.toml` jest w wykazie MF (URZĄD SKARBOWY W BOLESŁAWCU), więc odbiorca
    VAT to nazwa z wykazu, bez adresu. PIT jest odmową bez kwoty, więc nie ma odbiorcy. Kwota VAT jest nieznana."""
    cfg, conn = _cfg_conn(tmp_path, kod_urzedu_skarbowego="0202", z_profilem=False)
    try:
        wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES)
        pit, _skladka, vat = wynik.pozycje

        assert pit.odbiorca == ""
        assert vat.kwota_tekst == "—"
        assert vat.odbiorca == "URZĄD SKARBOWY W BOLESŁAWCU"
    finally:
        conn.close()


def test_brak_profilu_kod_spoza_wykazu_daje_vat_komunikat_o_wykazie(tmp_path: Path):
    """Stan 2 bez profilu: kod 9999 nie ma wpisu w pakowanym wykazie, więc odbiorca VAT to komunikat „brak w wykazie”,
    a nie pusty napis i nie nazwa."""
    cfg, conn = _cfg_conn(tmp_path, kod_urzedu_skarbowego="9999", z_profilem=False)
    try:
        wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES)
        _pit, _skladka, vat = wynik.pozycje

        assert vat.odbiorca.startswith("kod 9999 — brak w wykazie z dnia ")
    finally:
        conn.close()


def test_brak_profilu_i_pusty_kod_daje_vat_komunikat_o_konfiguracji(tmp_path: Path):
    """Stan 3 bez profilu: `config.toml [jpk] kod_urzedu_skarbowego` jest puste, więc odbiorca VAT to komunikat
    o BRAKU KONFIGURACJI, inny niż komunikat o braku w wykazie."""
    cfg, conn = _cfg_conn(tmp_path, kod_urzedu_skarbowego=None, z_profilem=False)
    try:
        wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES)
        _pit, _skladka, vat = wynik.pozycje

        assert vat.odbiorca.startswith("brak konfiguracji: config.toml [jpk] kod_urzedu_skarbowego jest puste")
    finally:
        conn.close()
