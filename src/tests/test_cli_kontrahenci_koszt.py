"""Koszt zapłat faktury zakupu z wiersza poleceń.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel. Sprawdzane są
wypisane komunikaty i kody wyjścia. Sieci nie ma: `httpx.Client` jest na czas
testu podmieniony na `httpx.MockTransport`, tak jak w
`test_cli_kontrahenci_rachunek.py`."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

_NIP_DOSTAWCY = "1111111111"
_RACHUNEK = "61 1090 1014 0000 0712 1981 2874"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zasiej_fakture_zakupu(repo: Path, brutto: str = "18450.00", numer: str = "FZ/1") -> int:
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, '2026-08-20',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', 'PLN', ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (f"KSEF-{numer}", numer, _NIP_DOSTAWCY, NIP_TESTOWY, brutto, brutto),
    )
    conn.commit()
    id_faktury = int(kursor.lastrowid)
    conn.close()
    return id_faktury


def _odpowiedz_mf_nie() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "result": {
                    "accountAssigned": "NIE",
                    "requestId": "MF-CLI-KOSZT",
                    "requestDateTime": "27-08-2026 09:15:00",
                }
            },
        )

    return httpx.MockTransport(handler)


def _bez_sieci(monkeypatch, transport: httpx.MockTransport) -> None:
    oryginalny = httpx.Client

    def fabryka(*args, **kwargs):
        kwargs["transport"] = transport
        return oryginalny(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fabryka)


def test_zaplata_bez_rachunku_zapisana_z_wiersza_polecen_wyklucza_koszt(repo, capsys):
    """Gotówka 20 000 zł za fakturę z 20.08.2026 zapisana 1.03.2027: koszt
    wyłączony w 03.2027 (art. 22p ust. 1 pkt 1 PIT, płatność bez rachunku
    wyklucza koszt niezależnie od daty faktury)."""
    id_faktury = _zasiej_fakture_zakupu(repo, brutto="20000.00")

    kod = _uruchom(
        repo,
        "kontrahenci",
        "zaplata-bez-rachunku",
        "--faktura",
        str(id_faktury),
        "--kwota",
        "20000",
        "--data",
        "2027-03-01",
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "Zmniejsz koszty w miesiącu 03.2027 o 20000,00 zł" in wyjscie


def test_zaplata_bez_rachunku_odmawia_gdy_ta_sama_zaplata_jest_juz_reczna_na_metodzie_kasowej(repo, capsys):
    """Ręczna zapłata kasowa 20 000 zł z 1.03.2027 już stoi (wpis zapisany jako 20000.00). Gotówka 20000 tego dnia to
    ta sama zapłata: odmowa z numerem wpisu, kodem 1 i komunikatem BŁĄD, a nie wyjątkiem. Wiersza gotówki nie ma."""
    id_faktury = _zasiej_fakture_zakupu(repo, brutto="20000.00")
    conn = db.polacz(repo / "dane" / "k.db")
    kursor = conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-03-01', '20000.00')",
        (id_faktury,),
    )
    conn.commit()
    id_wpisu = int(kursor.lastrowid)
    conn.close()

    kod = _uruchom(
        repo,
        "kontrahenci",
        "zaplata-bez-rachunku",
        "--faktura",
        str(id_faktury),
        "--kwota",
        "20000",
        "--data",
        "2027-03-01",
    )

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD: Zapłata" in wyjscie
    assert "z 2027-03-01 za fakturę" in wyjscie
    assert f"wpis nr {id_wpisu}" in wyjscie
    assert f"podatki vat-kasowy cofnij --rodzaj zakup --id {id_wpisu}" in wyjscie
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        liczba = conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0]
    finally:
        conn.close()
    assert liczba == 0


def test_zaw_nr_z_wiersza_polecen_zapisany_i_odrzucony_przy_zlym_rachunku(repo, capsys):
    assert _uruchom(
        repo,
        "kontrahenci",
        "zaw-nr",
        "--nip",
        _NIP_DOSTAWCY,
        "--rachunek",
        _RACHUNEK,
        "--data",
        "2027-02-13",
    ) == 0
    assert "Zapisano ZAW-NR" in capsys.readouterr().out

    assert _uruchom(
        repo,
        "kontrahenci",
        "zaw-nr",
        "--nip",
        _NIP_DOSTAWCY,
        "--rachunek",
        "PL 12 3456",
        "--data",
        "2027-02-13",
    ) == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_sprawdzenie_z_faktura_podaje_komunikat_kosztu_przed_zaplata_spoza_wykazu(
    repo, capsys, monkeypatch
):
    """Rachunek spoza wykazu daje kod 1 i, dla faktury sprzed 1.01.2027,
    informację o przepisie, który obowiązuje dla tej faktury. Bez zapłat
    w bazie koszt nie wymaga korekty."""
    _bez_sieci(monkeypatch, _odpowiedz_mf_nie())
    id_faktury = _zasiej_fakture_zakupu(repo)

    kod = _uruchom(
        repo,
        "kontrahenci",
        "sprawdz-rachunek",
        "--nip",
        _NIP_DOSTAWCY,
        "--rachunek",
        _RACHUNEK,
        "--faktura",
        str(id_faktury),
        "--kwota",
        "18450",
        "--data",
        "2026-08-27",
    )

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "w brzmieniu do 31.12.2026" in wyjscie
    assert "Koszt nie wymaga korekty" in wyjscie


def test_zaplata_bez_rachunku_bez_daty_odmawia_i_nic_nie_zapisuje(repo, capsys):
    """C168#6: dzień zapłaty gotówką wyznacza miesiąc wyłączenia kosztu, więc
    program nie podstawia dzisiejszej daty. Bez `--data` parser odmawia (kod 2),
    a wiersz zapłaty nie powstaje. Przed poprawką zapłata zapisywała się z dzisiejszą datą."""
    id_faktury = _zasiej_fakture_zakupu(repo)

    with pytest.raises(SystemExit) as blad:
        _uruchom(
            repo,
            "kontrahenci",
            "zaplata-bez-rachunku",
            "--faktura",
            str(id_faktury),
            "--kwota",
            "20000",
        )

    assert blad.value.code == 2
    assert "--data" in capsys.readouterr().err
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        liczba = conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0]
    finally:
        conn.close()
    assert liczba == 0


def test_zaplata_bez_rachunku_za_fakture_w_walucie_obcej_pokazuje_ostrzezenie(repo, capsys):
    """C038#9: gotówka za fakturę w EUR nie idzie przez rachunek, więc program nie liczy od niej różnicy kursowej.
    Komunikat po zapisie ma to powiedzieć, tak samo jak okno i strona."""
    id_faktury = _zasiej_fakture_zakupu(repo)
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (id_faktury,))
        conn.commit()
    finally:
        conn.close()

    kod = _uruchom(
        repo,
        "kontrahenci",
        "zaplata-bez-rachunku",
        "--faktura",
        str(id_faktury),
        "--kwota",
        "20000",
        "--data",
        "2027-03-01",
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "Zapłata bez rachunku za fakturę w walucie EUR: program nie liczy różnicy kursowej" in wyjscie
