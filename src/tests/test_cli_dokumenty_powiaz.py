"""`dokumenty powiaz` z wiersza poleceń.

Do tej zmiany `uslugi.dokumenty.powiaz_z_encja` istniała od migracji
0019, ale nie miała ŻADNEGO wywołania produkcyjnego — tylko testy
jednostkowe usługi (`test_dokumenty.py`). Kod `dokument_niepowiazany`
(`uslugi.rozliczenie._problemy_dokumenty`) podpowiadał „powiąż ten
dokument", ale ani CLI, ani GUI nie dawały właścicielowi jak to zrobić
poza ręcznym `UPDATE`.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel — wzorzec
z `test_cli_dokumenty_ustaw_date.py`."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.stare_fikstury import NIP_TESTOWY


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
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _dodaj_dokument(repo: Path, nazwa: str, *extra: str) -> None:
    plik = repo / nazwa
    plik.write_bytes(f"tresc-{nazwa}".encode())
    kod = _uruchom(
        repo, "dokumenty", "dodaj", str(plik), "--rodzaj", "faktura_zakupu", *extra
    )
    assert kod == 0, f"rejestracja {nazwa} nie powiodła się"


def _problemy_kody(repo: Path, okres: str) -> set[str]:
    cfg = core_config.wczytaj(sciezka_config=str(repo / "config.toml"))
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, okres)
    finally:
        conn.close()
    return {p.kod for p in stan.problemy}


def _wstaw_fakture_zakupu(repo: Path, *, faktura_id: int = 1) -> None:
    """: `powiaz_z_encja` teraz sprawdza istnienie encji — id musi
    wskazywać na PRAWDZIWY wiersz `faktura_zakupu`, nie dowolną liczbę."""
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        conn.execute(
            """
            INSERT INTO faktura_zakupu (
                id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
                nabywca_nip, data_wystawienia, data_przyjecia_ksef,
                data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto,
                waluta, sciezka_xml, status_walidacji_xsd
            ) VALUES (?, 'NR-KSEF-88-POWIAZ', 'FV/88/1', '1112223344',
                      'Dostawca Testowy', ?, '2026-08-05', '2026-08-05',
                      '2026-08-05', '2026-08-05', 1000.00, 230.00, 1230.00,
                      'PLN', 'zakup.xml', 'ok')
            """,
            (faktura_id, NIP_TESTOWY),
        )
        conn.commit()
    finally:
        conn.close()


def test_powiaz_zdejmuje_blokade_dokument_niepowiazany(repo, capsys):
    """Dowód od strony bramki: blokada trzyma jako
    `dokument_niepowiazany` -> właściciel robi dokładnie to, co mówi
    `problem.rozwiazanie` -> blokada ustępuje."""
    _dodaj_dokument(repo, "faktura.pdf", "--data", "2026-08-10")
    _wstaw_fakture_zakupu(repo, faktura_id=42)
    assert "dokument_niepowiazany" in _problemy_kody(repo, "2026-08")
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "dokumenty",
        "powiaz",
        "--id",
        "1",
        "--encja-typ",
        "faktura_zakupu",
        "--encja-id",
        "42",
    )

    assert kod == 0
    assert "powiązany jako faktura_zakupu #42" in capsys.readouterr().out
    assert "dokument_niepowiazany" not in _problemy_kody(repo, "2026-08")


def test_powiaz_dopuszcza_encja_typ_srodek_trwaly(repo, capsys):
    """Powiązanie ze środkiem trwałym miało
    czytelnika bez pisarza — `kpir.srodki_trwale` buduje
    `dokumenty_powiazane` z `encja_typ='srodek_trwaly'` do widoku
    szczegółów, ale `powiaz_z_encja` nigdy nie miała wywołującego, który
    by ten typ zapisał. Ten CLI, budowany i tak dla faktur, jest tą
    brakującą drogą zapisu — o ile dopuszcza `srodek_trwaly` jako
    `--encja-typ`, co ten test dowodzi wprost."""
    _dodaj_dokument(repo, "ot.pdf", "--data", "2026-08-10")
    #: `--encja-id` musi wskazywać na PRAWDZIWY środek trwały —
    # `kpir srodek-trwaly przyjmij` na świeżej bazie daje id=1.
    assert (
        _uruchom(
            repo, "kpir", "srodek-trwaly", "przyjmij", "--nazwa", "Laptop",
            "--kst", "491", "--data", "2026-08-01", "--wartosc", "6000.00",
            "--stawka", "0.30",
        )
        == 0
    )
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "dokumenty",
        "powiaz",
        "--id",
        "1",
        "--encja-typ",
        "srodek_trwaly",
        "--encja-id",
        "1",
    )

    assert kod == 0
    assert "powiązany jako srodek_trwaly #1" in capsys.readouterr().out


def test_powiaz_niepoprawny_encja_typ_odmawia_przez_argparse(repo, capsys):
    with pytest.raises(SystemExit):
        _uruchom(
            repo,
            "dokumenty",
            "powiaz",
            "--id",
            "1",
            "--encja-typ",
            "cos-innego",
            "--encja-id",
            "1",
        )


def test_powiaz_nieistniejacy_dokument_konczy_sie_bledem_a_nie_tracebackiem(repo, capsys):
    kod = _uruchom(
        repo,
        "dokumenty",
        "powiaz",
        "--id",
        "999",
        "--encja-typ",
        "faktura_zakupu",
        "--encja-id",
        "1",
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
