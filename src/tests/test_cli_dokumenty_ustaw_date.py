"""`dokumenty ustaw-date` z wiersza poleceń.

Do tej zmiany blokada `dokument_niezaksiegowany`
(`uslugi.rozliczenie._problemy_dokumenty`) podpowiadała w polu
„rozwiazanie" — widocznym m.in. w `rozliczenie status` — „uzupełnij
datę", ale żadne polecenie CLI tego nie robiło. `dokumenty` miało tylko
`dodaj`, `lezace`, `wersje`. Właściciel dostawał odmowę zamknięcia
miesiąca z instrukcją, której nie dało się wykonać.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel — wzorzec
z `test_cli_ksef_dosylka_bledy.py` i innych testów CLI."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import NIP_TESTOWY, zasiej_zbieg_tytulow_w_pliku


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
    zasiej_zbieg_tytulow_w_pliku(tmp_path / "dane" / "k.db")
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


def _data_dokumentu(repo: Path, dokument_id: int) -> str | None:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        return conn.execute(
            "SELECT data_dokumentu FROM dokument WHERE id = ?", (dokument_id,)
        ).fetchone()[0]
    finally:
        conn.close()


def test_ustaw_date_bez_daty_dziala_i_zdejmuje_blokade_rozliczenia(repo, capsys):
    _dodaj_dokument(repo, "bez-daty.pdf")
    capsys.readouterr()

    kod = _uruchom(repo, "dokumenty", "ustaw-date", "--id", "1", "--data", "2026-08-15")

    assert kod == 0
    assert "data ustawiona na 2026-08-15" in capsys.readouterr().out
    assert _data_dokumentu(repo, 1) == "2026-08-15"

    # Regres na sedno: `rozliczenie status` już nie widzi tego
    # dokumentu jako problemu SIERPNIA — data go stamtąd wyprowadziła
    # (dokument nadal blokuje przez brak księgowania, ale to inna
    # kategoria niż ta, którą tu naprawiamy).
    assert _uruchom(repo, "rozliczenie", "status", "--okres", "2026-09") == 0


def test_zla_data_konczy_sie_bledem_a_nie_tracebackiem(repo, capsys):
    _dodaj_dokument(repo, "cel.pdf")
    capsys.readouterr()

    kod = _uruchom(repo, "dokumenty", "ustaw-date", "--id", "1", "--data", "31-lutego")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_nieistniejacy_dokument_konczy_sie_bledem_a_nie_tracebackiem(repo, capsys):
    kod = _uruchom(repo, "dokumenty", "ustaw-date", "--id", "999", "--data", "2026-08-15")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_zaksiegowany_dokument_odmawia_przez_cli(repo, capsys):
    _dodaj_dokument(repo, "do-zaksiegowania.pdf", "--data", "2026-08-01")
    conn = db.polacz(repo / "dane" / "k.db")
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (id, nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto,
             waluta, sciezka_xml, status_walidacji_xsd, status_ksiegowania)
        VALUES (1, 'NR-KSEF-CLI-USTAW-1', 'FZ/CLI/1', '2026-08-01',
                '2026-08-01', '2026-08-01', '2026-08-01', 100.0, 23.0, 123.0,
                'PLN', 'zakup.xml', 'ok', 'zaksiegowana')
        """
    )
    conn.execute(
        "UPDATE dokument SET encja_typ = 'faktura_zakupu', encja_id = 1 WHERE id = 1"
    )
    conn.commit()
    conn.close()
    capsys.readouterr()

    kod = _uruchom(repo, "dokumenty", "ustaw-date", "--id", "1", "--data", "2026-09-01")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _data_dokumentu(repo, 1) == "2026-08-01"


def test_zamkniety_miesiac_odmawia_przez_cli(repo, capsys):
    assert _uruchom(repo, "kpir", "zamknij", "--okres", "2026-07") == 0
    _dodaj_dokument(repo, "z-otwartego.pdf", "--data", "2026-08-01")
    capsys.readouterr()

    kod = _uruchom(repo, "dokumenty", "ustaw-date", "--id", "1", "--data", "2026-07-20")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD" in wydruk
    assert "2026-07" in wydruk
    assert _data_dokumentu(repo, 1) == "2026-08-01"


def test_ustaw_date_zmienia_kod_blokady_nie_zdejmuje_jej(repo):
    """Sedno: `dokumenty.model.niezaksiegowane`
    filtruje wyłącznie po `encja_typ IS NULL`, bez warunku na datę —
    `ustaw-date` NIGDY nie zdejmuje blokady TEGO miesiąca, tylko zwęża,
    do którego miesiąca dokument w ogóle należy. Dowód od strony bramki:
    blokada trzyma jako `dokument_bez_daty` -> `ustaw-date` na datę
    W TYM SAMYM miesiącu -> blokada wciąż trzyma, ale jako INNY kod
    (`dokument_niepowiazany`) — dokładnie to, co nowe `rozwiazanie`
    obiecuje, i dokładnie to, czego stary, sklejony komunikat nie mówił."""
    _dodaj_dokument(repo, "bez-daty-3.pdf")

    def _kody(okres: str) -> set[str]:
        cfg, conn = None, db.polacz(repo / "dane" / "k.db")
        from eliczydlo.core import config as core_config

        cfg = core_config.wczytaj(sciezka_config=str(repo / "config.toml"))
        try:
            stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, okres)
        finally:
            conn.close()
        return {p.kod for p in stan.problemy}

    assert "dokument_bez_daty" in _kody("2026-08")

    kod = _uruchom(repo, "dokumenty", "ustaw-date", "--id", "1", "--data", "2026-08-20")
    assert kod == 0

    kody_po = _kody("2026-08")
    assert "dokument_bez_daty" not in kody_po
    assert "dokument_niepowiazany" in kody_po


def test_wiadomosc_rozliczenia_wskazuje_dzialajace_polecenie(repo):
    """ sedno: komunikat blokady ma wskazywać polecenie, które
    NAPRAWDĘ istnieje w CLI, nie samo słowo „uzupełnij datę". Dokument
    BEZ daty — to jedyny przypadek, dla którego `ustaw-date` w ogóle jest
    remedium (kod `dokument_bez_daty`,: dokument Z datą trafia w
    `dokument_niepowiazany`, którego `ustaw-date` nie dotyczy)."""
    _dodaj_dokument(repo, "bez-daty.pdf")

    cfg, conn = None, db.polacz(repo / "dane" / "k.db")
    from eliczydlo.core import config as core_config

    cfg = core_config.wczytaj(sciezka_config=str(repo / "config.toml"))
    try:
        stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, "2026-08")
    finally:
        conn.close()

    problem = next(p for p in stan.problemy if p.kod == "dokument_bez_daty")
    assert "dokumenty ustaw-date --id 1 --data" in problem.rozwiazanie
