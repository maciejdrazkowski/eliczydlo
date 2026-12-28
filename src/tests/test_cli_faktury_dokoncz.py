"""`faktury dokoncz-ksiegowanie` z wiersza poleceń (uwaga C139#7 z recenzji).

Przed poprawką CLI przekazywało `gtu=` i `tp=` do `uslugi.faktury.dokoncz_ksiegowanie`
oraz `uslugi.ksiegi_dokumenty.dokoncz_dekretacje`, a żadna z tych funkcji tych parametrów
nie ma. Każde wywołanie kończyło się `TypeError`, zanim usługa sprawdziła fakturę.
GTU i TP usługa czyta z zapisanej faktury (`rejestr_vat.model.gtu_i_tp_faktury`).

Test jest czerwony bez poprawki: `main` rzuca `TypeError`, a nie zwraca odmowy.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi.faktury import FakturaNiezaksiegowana
from eliczydlo.uslugi.ksiegi_dokumenty import WynikDokonczeniaDekretacji
from tests.conftest import NIP_TESTOWY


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


def test_dokoncz_faktury_bez_braku_odmawia_komunikatem(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    kod = main(["--config", str(repo / "config.toml"), "faktury", "dokoncz-ksiegowanie", "--faktura", "999"])

    assert kod == 1
    assert "nie ma niedokończonego księgowania" in capsys.readouterr().out


def _faktura_fk() -> FakturaNiezaksiegowana:
    return FakturaNiezaksiegowana(
        faktura_id=1,
        numer="FK/2027/1",
        rok=2027,
        data_wystawienia=None,
        data_sprzedazy=None,
        miesiac=None,
        status="wyslana",
        nr_ksef="1122003017-20270410-1A2B3C400002-12",
        netto=Decimal("-500.00"),
        nabywca_nip="1111111111",
        nabywca_nazwa="Odbiorca testowy",
        nabywca_kod_kraju="PL",
        potwierdzono_9a=False,
        brak_kpir=True,
        brak_rejestru_vat=True,
        brak_daty_wystawienia=True,
        miesiac_zamkniety=False,
    )


def test_dokoncz_odmowa_po_wysylce_nie_zaczyna_od_domknieto(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Odmowa dokończenia po wysyłce wraca wynikiem bez dekretu i bez rejestru. CLI ma najpierw powiedzieć, że
    księgowanie nie jest domknięte, a nie „Domknięto”. Stary kod drukował „Domknięto” bezwarunkowo, więc asercja
    o braku tego słowa pada."""
    wynik = WynikDokonczeniaDekretacji(
        faktura=_faktura_fk(),
        dekret_id=None,
        rejestr_vat_id=None,
        nie_dokonczono="Faktura FK/2027/1 JEST w KSeF, ale program nie dokończył zapisu po wysyłce.",
    )
    monkeypatch.setattr(polecenia, "dokoncz_ksiegowanie", lambda *_a, **_k: wynik)

    kod = main(["--config", str(repo / "config.toml"), "faktury", "dokoncz-ksiegowanie", "--faktura", "1"])

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "Księgowanie faktury FK/2027/1 NIE jest domknięte" in wyjscie
    assert "Domknięto" not in wyjscie
    assert "NIE DOKOŃCZONO po wysyłce do KSeF: Faktura FK/2027/1 JEST w KSeF" in wyjscie
