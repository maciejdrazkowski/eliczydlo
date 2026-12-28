"""`rejestr-vat eksportuj-{sprzedaz|zakup}` z wiersza poleceń.

Drugi taki sam sierociniec, co trzy eksporty KPIR z: `rejestr_vat.
eksport.eksportuj_sprzedaz/_zakup` istniały wyłącznie jako skutek
uboczny `uslugi.eksport.eksportuj_po_zmianie` — bez żadnej drogi, którą
właściciel mógłby je odtworzyć NA ŻĄDANIE. Eksport audytowy jest
tym, co trafia do kontroli skarbowej — plik zgubiony albo uszkodzony
musiał dotąd czekać na przypadkową kolejną mutację księgi.

`uslugi.rejestr_vat.eksportuj_sprzedaz/_zakup(cfg, conn)` są
re-eksportem czystym: bez `kontekst`, bez wpisu w dzienniku — wzorem
`uslugi.bank.eksportuj_wyciagi`, nie wzorem: rejestr VAT dzieli się
na lata TAK SAMO jak wyciągi bankowe (kolumna `okres`), więc zwracają
`list[Path]` (jeden plik na rok), nie `Path | None`.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.conftest import NIP_TESTOWY
from tests.test_rejestr_vat_model import plik_xml_zakupu


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _liczba_wpisow_dziennika(repo: Path) -> int:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        row = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()
        return int(row[0])
    finally:
        conn.close()


def _wiersze_csv(sciezka: Path) -> list[dict[str, str]]:
    with sciezka.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _wstaw_fakture_zakupu(repo: Path, *, faktura_id: int = 1) -> None:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        # Zakup z KSeF z prawem pełnym: zasilanie odmawia bez czytelnego pliku FA(3).
        sciezka_xml = plik_xml_zakupu(conn, f"zakup-{faktura_id}")
        conn.execute(
            """
            INSERT INTO faktura_zakupu (
                id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
                data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
                data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
            ) VALUES (?, 'NR-KSEF-ZAKUP-1', 'FV/ZAKUP/1', '1112223344', 'Dostawca Testowy',
                      ?, '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                      1000.00, 230.00, 1230.00, 'PLN', ?, 'ok')
            """,
            (faktura_id, NIP_TESTOWY, sciezka_xml),
        )
        conn.commit()
    finally:
        conn.close()


def _wstaw_fakture_sprzedazy_i_zasil_rejestr(repo: Path) -> None:
    # Wprost buduje `faktura_sprzedazy`/`pozycja_faktury_sprzedazy` i woła
    # `rejestr_vat.model.zasilanie_sprzedaz` — tak jak `test_rejestr_vat_
    # model.py`.
    # `kpir zaksieguj przychod` NIE zasila rejestru VAT sprzedaży (to robi
    # wyłącznie `uslugi.faktury.wystaw_i_zaksieguj`, ścieżka wymagająca
    # sieci/KSeF — poza zakresem tego testu re-eksportu).
    from eliczydlo.rejestr_vat import model as rv_model

    conn = db.polacz(repo / "dane" / "k.db")
    try:
        cur = conn.execute(
            """
            INSERT INTO faktura_sprzedazy (
                numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
                sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
                tryb_vat, netto, vat, brutto, status, nr_ksef
            ) VALUES ('FV/2026/1', 2026, 1, '2026-08-10', '2026-08-10', ?, '1112223344',
                      'Odbiorca Testowy', 'ul. Testowa 1', 'vat', '1000', '230', '1230',
                      'przyjeta', '1234567890-20260810-ABCDEF123456-A1')
            """,
            (NIP_TESTOWY,),
        )
        faktura_id = db.wymagany_lastrowid(cur)
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto
            ) VALUES (?, 1, 'Usługa testowa', '1', 'szt', '1000', '1000', '23', '230', '1230')
            """,
            (faktura_id,),
        )
        rv_model.zasilanie_sprzedaz(conn, faktura_id)
        conn.commit()
    finally:
        conn.close()


# --- sprzedaz ---


def test_sprzedaz_pusty_rejestr_odmawia_i_nie_pisze_pliku(repo, capsys):
    assert _uruchom(repo, "rejestr-vat", "eksportuj-sprzedaz") == 0
    wyjscie = capsys.readouterr().out
    assert "Brak pozycji w rejestrze VAT sprzedaży" in wyjscie
    assert not (repo / "dane" / "eksport").exists() or not list(
        (repo / "dane" / "eksport").glob("rejestr-vat-sprzedaz-*.csv")
    )


def test_sprzedaz_reeksport_na_zadanie_bez_nowej_mutacji(repo, capsys):
    assert _uruchom(repo, "kpir", "status") == 0
    capsys.readouterr()
    _wstaw_fakture_sprzedazy_i_zasil_rejestr(repo)
    wpisow_przed = _liczba_wpisow_dziennika(repo)

    # W przeciwieństwie do (gdzie CLI mutuje przez `uslugi.kpir` i
    # eksportuje od razu), tu wiersz w rejestrze powstał wprost przez
    # `rv_model.zasilanie_sprzedaz` (patrz helper), bez eksportu —
    # `rejestr-vat eksportuj-sprzedaz` musi umieć zregenerować plik,
    # który jeszcze nigdy nie istniał, nie tylko odtworzyć usunięty.
    sciezka = repo / "dane" / "eksport" / "rejestr-vat-sprzedaz-2026.csv"
    assert not sciezka.exists()

    assert _uruchom(repo, "rejestr-vat", "eksportuj-sprzedaz") == 0
    wyjscie = capsys.readouterr().out
    assert f"eksport: {sciezka}" in wyjscie
    assert sciezka.exists()

    wiersze = _wiersze_csv(sciezka)
    assert [w["okres"] for w in wiersze] == ["2026-08"]
    # Ręcznie: faktura netto 1000,00 zł i VAT 230,00 zł na 23 %. K_19 to netto, K_20 to VAT (jak w JPK).
    assert [(Decimal(w["k_19"]), Decimal(w["k_20"])) for w in wiersze] == [(Decimal("1000"), Decimal("230"))]

    # Re-eksport na żądanie nie jest operacją księgową — nie zostawia
    # nowego wpisu w dzienniku, tak jak `uslugi.bank.eksportuj_wyciagi`.
    assert _liczba_wpisow_dziennika(repo) == wpisow_przed


# --- zakup ---


def test_zakup_pusty_rejestr_odmawia_i_nie_pisze_pliku(repo, capsys):
    assert _uruchom(repo, "rejestr-vat", "eksportuj-zakup") == 0
    wyjscie = capsys.readouterr().out
    assert "Brak pozycji w rejestrze VAT zakupu" in wyjscie
    assert not (repo / "dane" / "eksport").exists() or not list(
        (repo / "dane" / "eksport").glob("rejestr-vat-zakup-*.csv")
    )


def test_zakup_reeksport_na_zadanie_bez_nowej_mutacji(repo, capsys):
    assert (
        _uruchom(
            repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-07-14",
            "--wartosc", "0", "--spis-pusty",
        )
        == 0
    )
    capsys.readouterr()
    _wstaw_fakture_zakupu(repo)
    assert (
        _uruchom(
            repo,
            "kpir",
            "zaksieguj",
            "zakup",
            "--faktura-id",
            "1",
            "--miesiac",
            "2026-08",
            "--kolumna",
            "15",
            "--odliczenie",
            "pelne",
            # Kolumna KPIR to decyzja ksiegowa, bez domyślnej: test wskazuje 15 (pozostałe wydatki) wprost.
            "--kolumna",
            "15",
        )
        == 0
    )
    capsys.readouterr()
    wpisow_przed = _liczba_wpisow_dziennika(repo)

    sciezka = repo / "dane" / "eksport" / "rejestr-vat-zakup-2026.csv"
    assert sciezka.exists()
    sciezka.unlink()

    assert _uruchom(repo, "rejestr-vat", "eksportuj-zakup") == 0
    wyjscie = capsys.readouterr().out
    assert f"eksport: {sciezka}" in wyjscie
    assert sciezka.exists()

    wiersze = _wiersze_csv(sciezka)
    assert [w["okres"] for w in wiersze] == ["2026-08"]
    # Ręcznie: faktura netto 1000,00 zł i VAT 230,00 zł, pełne odliczenie. K_42 to netto, K_43 to VAT.
    assert [(Decimal(w["k_42"]), Decimal(w["k_43"])) for w in wiersze] == [(Decimal("1000"), Decimal("230"))]
    assert _liczba_wpisow_dziennika(repo) == wpisow_przed


def test_kpir_status_bez_roku_pokazuje_biezacy_rok(repo, capsys, monkeypatch):
    """Bez `--rok` status pokazuje bieżący rok, a nie rok założenia firmy: firma założona w 2026
    w maju 2027 ma w pierwszej linii rok=2027. Przed poprawką domyślny rok był `data_rozpoczecia.year`,
    więc wydruk zawierał rok=2026."""
    monkeypatch.setattr(
        "eliczydlo.core.zegar.teraz", lambda: datetime(2027, 5, 10, 10, 0, tzinfo=timezone.utc)
    )
    assert _uruchom(repo, "kpir", "status") == 0
    pierwsza = capsys.readouterr().out.splitlines()[0]
    assert "rok=2027" in pierwsza
