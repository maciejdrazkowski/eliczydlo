"""`faktury wystaw` z wiersza poleceń — ostrzeżenie białej listy VAT
dociera do TERMINALA.

Do tej zmiany `faktury.wystaw.wystaw` sam wypisywał ostrzeżenie
(`print(f"OSTRZEŻENIE (biała lista VAT): {ostrzezenie}")`) — funkcja
domenowa z dokładnie jednym odbiorcą: kimkolwiek, kto akurat patrzy w
terminal. Właściciel wystawiający fakturę Z OKNA programu nigdy tego
ostrzeżenia nie widział, bo `print` nie ma jak dotrzeć do GUI.
Ostrzeżenie o statusie VAT kontrahenta niesie realną konsekwencję
podatkową (prawo do zaliczenia wydatku w koszty przy zapłacie na
rachunek spoza wykazu) — komunikat bez odbiorcy jest gorszy niż jego
brak, bo program wygląda, jakby ostrzegał.

`WynikWystawienia.ostrzezenia_bialej_listy` niesie tę samą informację
jako pole wyniku od zawsze (oba miejsca `return WynikWystawienia`
w `faktury/wystaw.py` już je wypełniają) — CLI (`__main__.py::_polecenie
_faktury_wystaw`) czyta je stamtąd i wypisuje NIEZALEŻNIE od wewnętrznego
`print`. Usunięcie `print` z `wystaw` nie ma więc prawa odebrać
ostrzeżenia jedynemu odbiorcy, który je dziś ma — CLI ma WŁASNĄ,
niezależną drogę do tego samego pola.

Ten test dowodzi tego od strony ODBIORCY: nie że `wystaw` GENERUJE
ostrzeżenie (to już sprawdza `test_faktury_wystaw.py::test_biala_lista_
odpowiedz_ze_statusem_innym_niz_czynny_trafia_do_wyniku_i_bazy`
bezpośrednio na zwróconym `WynikWystawienia`), tylko że WOŁAJĄCY z
zewnątrz — właściciel patrzący w terminal — faktycznie je dostaje.

Ostrzeżenie powstaje tu bez żadnego mocka HTTP: `_zablokuj_siec_httpx`
(`conftest.py`, autouse) blokuje realną sieć w KAŻDYM teście, a
`kontrahenci.bialalista.sprawdz` łapie błąd sieci i zwraca
`WynikWeryfikacji(blad=...)`, którego `.ostrzezenia` niesie właśnie
komunikat o nieudanej weryfikacji — naturalne, niepreparowane
ostrzeżenie, dokładnie takie, jakie dostanie właściciel bez internetu.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel — wzorzec
z `test_cli_bank_rachunek.py`."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from tests.stare_fikstury import NIP_TESTOWY

_IBAN_WLASNY = "PL61109010140000071219812874"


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
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _wystaw_fakture_offline(repo: Path, *, nabywca_nip: str) -> int:
    return _uruchom(
        repo,
        "faktury",
        "wystaw",
        "--rok",
        "2026",
        "--data",
        "2026-12-20",
        "--miejsce",
        "Warszawa",
        "--sprzedawca-adres-l1",
        "ul. Testowa 1",
        "--sprzedawca-adres-l2",
        "00-001 Warszawa",
        "--nip",
        nabywca_nip,
        "--nazwa",
        "Kontrahent Testowy",
        "--adres-l1",
        "ul. Nabywcy 2",
        "--adres-l2",
        "00-002 Warszawa",
        "--pozycja",
        "Usługa testowa:1:szt:1000.00:23",
        "--jst", "nie", "--gv", "nie", "--tryb-vat",
        "vat",
        "--tryb",
        "offline",
    )


def test_ostrzezenie_bialej_listy_trafia_na_terminal_bez_wewnetrznego_print(repo, capsys):
    """Dowód od strony odbiorcy: sieć jest zablokowana przez
    autouse `_zablokuj_siec_httpx`, więc `bialalista.sprawdz` kończy
    się `blad`-em, a `WynikWystawienia.ostrzezenia_bialej_listy` niesie
    ostrzeżenie o nieudanej weryfikacji. CLI ma je wypisać SAMO, z
    własnej pętli po polu wyniku — nie dzięki `print` wewnątrz
    `wystaw` (usuniętemu w tej zmianie)."""
    assert (
        _uruchom(
            repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa",
            "--iban", _IBAN_WLASNY, "--domyslny",
        )
        == 0
    )
    # Ksiegowanie przychodu z faktury wymaga remanentu poczatkowego
    # jako pozycji nr 1 ksiegi (kpir/model.py::wymagaj_remanent) —
    # bez zwiazku z bialej listy VAT, warunek wstepny kazdego
    # ksiegowania przez CLI w swiezej bazie.
    assert (
        _uruchom(
            repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01",
            "--wartosc", "0", "--spis-pusty",
        )
        == 0
    )
    capsys.readouterr()

    kod = _wystaw_fakture_offline(repo, nabywca_nip="1111111111")

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "OSTRZEŻENIE:" in wydruk
    assert "1111111111" in wydruk
    assert "nie udało się zweryfikować" in wydruk.lower()
