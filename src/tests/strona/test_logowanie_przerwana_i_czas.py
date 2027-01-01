"""Wyrównanie czasu przy nieznanym loginie, ślad po przerwanej próbie drugiego składnika i ślad po odrzuconym passkey.

Dane są fikcyjne. Baza kont powstaje w katalogu tymczasowym.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.logowanie import haslo, konto, logowanie, passkey, polityka

TERAZ = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
LOGIN = "jan.kowalski"
HASLO = "Fikcyjne-haslo-2027"
KLIENT = logowanie.Klient(adres="198.51.100.7", klucz="klucz-adresu-testowy")
ID_PASSKEY = "identyfikator-fikcyjny"
KLUCZ_PASSKEY = "klucz-publiczny-fikcyjny"
LOGGER = "eliczydlo.strona.logowanie.logowanie"


@pytest.fixture
def baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = konta.otworz(tmp_path / "web.db")
    yield conn
    conn.close()


def _konto_id(conn: sqlite3.Connection) -> int:
    konto.zaloz(conn, LOGIN, HASLO, teraz=TERAZ)
    znalezione = konta.konto_po_loginie(conn, LOGIN)
    assert znalezione is not None
    return znalezione.id


class _Liczacy:
    """Opakowanie argon2, które zlicza sprawdzenia hasła. Wynik zostaje prawdziwy."""

    def __init__(self, prawdziwy: Any) -> None:
        self.prawdziwy = prawdziwy
        self.sprawdzen = 0

    def hash(self, tekst: str) -> str:
        return str(self.prawdziwy.hash(tekst))

    def verify(self, skrot: str, tekst: str) -> bool:
        self.sprawdzen += 1
        return bool(self.prawdziwy.verify(skrot, tekst))


def _komunikaty(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [rekord for rekord in caplog.records if rekord.name == LOGGER]


# B3: czas odpowiedzi nie zdradza, czy login istnieje


def test_nieznany_login_liczy_tyle_samo_argon2_co_zle_haslo(
    baza: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    liczacy = _Liczacy(haslo._HASZER)
    monkeypatch.setattr(haslo, "_HASZER", liczacy)
    _konto_id(baza)
    liczacy.sprawdzen = 0

    brak = logowanie.sprawdz_haslo(
        baza, login="nie.ma.takiego", haslo_podane=HASLO, klient=KLIENT, teraz=TERAZ
    )
    po_braku = liczacy.sprawdzen
    zle = logowanie.sprawdz_haslo(
        baza,
        login=LOGIN,
        haslo_podane="Zle-haslo-2027-x",
        klient=logowanie.Klient(adres="198.51.100.8", klucz="inny-klucz"),
        teraz=TERAZ,
    )

    assert brak.powod == "zle_dane"
    assert zle.powod == "zle_dane"
    assert po_braku == 1
    assert liczacy.sprawdzen - po_braku == 1


# B4: przerwana próba drugiego składnika zostawia ślad


def test_blad_rozliczenia_przerwanej_proby_trafia_do_logu(
    baza: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    kid = _konto_id(baza)
    konto_obj = konta.konto_po_id(baza, kid)
    assert konto_obj is not None

    def zablokowanie_nie_wychodzi(*_args: object, **_kwargs: object) -> bool:
        raise sqlite3.OperationalError("zapis do web.db zablokowany")

    monkeypatch.setattr(konta, "zablokuj_po_bledach", zablokowanie_nie_wychodzi)
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        logowanie._rozlicz_przerwana(baza, konto_obj, KLIENT, TERAZ)

    bledy = [r for r in _komunikaty(caplog) if "przerwanej próby" in r.getMessage()]
    assert len(bledy) == 1
    assert bledy[0].exc_info is not None
    assert bledy[0].exc_info[0] is sqlite3.OperationalError


def test_przerwana_proba_przy_limicie_blokuje_konto(baza: sqlite3.Connection) -> None:
    kid = _konto_id(baza)

    def weryfikacja() -> logowanie._Zgodny | None:
        raise RuntimeError("weryfikacja przerwana")

    # Każda przerwana próba liczy się jak błąd, a ostatnia z limitu zakłada zwykłą blokadę
    for _ in range(polityka.BLEDY_DRUGIEGO_DO_BLOKADY):
        with pytest.raises(RuntimeError):
            logowanie._rozstrzygnij(baza, konto_id=kid, k=KLIENT, teraz=TERAZ, weryfikacja=weryfikacja)

    # Każda przerwana próba zostawia wpis w dzienniku, także ta, która zablokowała konto. Zakładanie konta dopisuje
    # własny wpis (etap serwis), więc zapytanie bierze tylko etap drugiego składnika
    wpisy = baza.execute(
        "SELECT etap, wynik, powod FROM dziennik_logowan WHERE login = ? AND etap = ? ORDER BY id",
        (LOGIN, "drugi_skladnik"),
    ).fetchall()
    assert wpisy == [("drugi_skladnik", "odmowa", "blad_weryfikacji")] * polityka.BLEDY_DRUGIEGO_DO_BLOKADY

    konto_obj = konta.konto_po_id(baza, kid)
    assert konto_obj is not None
    assert konto_obj.zablokowane_do is not None


def test_blad_zapisu_do_dziennika_nie_przesla_przerwania(
    baza: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    kid = _konto_id(baza)

    def zapis_nie_wychodzi(*_args: object, **_kwargs: object) -> None:
        raise sqlite3.OperationalError("zapis do web.db zablokowany")

    def weryfikacja() -> logowanie._Zgodny | None:
        raise RuntimeError("weryfikacja przerwana")

    monkeypatch.setattr(konta, "zapisz_logowanie", zapis_nie_wychodzi)
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        # Na zewnątrz wychodzi pierwotny wyjątek, a błąd dziennika idzie do logu z przyczyną
        with pytest.raises(RuntimeError, match="weryfikacja przerwana"):
            logowanie._rozstrzygnij(baza, konto_id=kid, k=KLIENT, teraz=TERAZ, weryfikacja=weryfikacja)

    bledy = [r for r in _komunikaty(caplog) if "Nie udało się zapisać w dzienniku" in r.getMessage()]
    assert len(bledy) == 1
    assert bledy[0].exc_info is not None
    assert bledy[0].exc_info[0] is sqlite3.OperationalError


# B5: odrzucony passkey ma przyczynę w logu


def _konto_z_passkey(baza: sqlite3.Connection) -> int:
    kid = _konto_id(baza)
    skladnik = passkey.SkladnikPasskey(identyfikator=ID_PASSKEY, klucz=KLUCZ_PASSKEY, licznik=0)
    konta.dodaj_drugi_skladnik(baza, kid, passkey.RODZAJ, skladnik.dane(), teraz=TERAZ)
    return kid


def _sprawdz(baza: sqlite3.Connection, kid: int, odpowiedz: dict[str, object]) -> logowanie.Wynik:
    konto_obj = konta.konto_po_id(baza, kid)
    assert konto_obj is not None
    return logowanie.sprawdz_passkey(
        baza,
        konto=konto_obj,
        odpowiedz=odpowiedz,
        wyzwanie="wyzwanie-fikcyjne",
        rp_id="ksiegi.example",
        origin="https://ksiegi.example",
        klient=KLIENT,
        teraz=TERAZ,
    )


def test_passkey_poprawny_podpis_zuzywa_licznik(baza: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    kid = _konto_z_passkey(baza)
    monkeypatch.setattr(passkey, "zweryfikuj_logowanie", lambda *_a, **_k: 5)

    wynik = _sprawdz(baza, kid, {"rawId": ID_PASSKEY})

    assert wynik.powod == ""
    assert wynik.konto_id == kid
    assert [s.licznik for s in logowanie.skladniki_passkey(baza, kid)] == [5]


def test_passkey_odrzucony_podpis_zostawia_przyczyne_w_logu(
    baza: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    kid = _konto_z_passkey(baza)

    def odrzucone(*_a: object, **_k: object) -> int:
        # Biblioteka zgłasza swój wyjątek, a passkey opakowuje go w odmowę z przyczyną w `__cause__`
        try:
            raise RuntimeError("rp_id nie zgadza się z origin")
        except RuntimeError as przyczyna:
            raise Odmowa(
                kod="passkey.odrzucone",
                komunikat="Logowanie passkey odrzucone.",
                co_dalej="Spróbuj ponownie.",
            ) from przyczyna

    monkeypatch.setattr(passkey, "zweryfikuj_logowanie", odrzucone)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        wynik = _sprawdz(baza, kid, {"rawId": ID_PASSKEY})

    assert wynik.powod == "zle_drugi"
    przyczyny = [r.getMessage() for r in _komunikaty(caplog) if "passkey" in r.getMessage()]
    assert len(przyczyny) == 1
    assert "passkey.odrzucone" in przyczyny[0]
    assert "rp_id nie zgadza się z origin" in przyczyny[0]


def test_passkey_obcy_skladnik_zostawia_przyczyne_w_logu(
    baza: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    kid = _konto_z_passkey(baza)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        wynik = _sprawdz(baza, kid, {"rawId": "obcy-identyfikator"})

    assert wynik.powod == "zle_drugi"
    przyczyny = [r.getMessage() for r in _komunikaty(caplog) if "wskazuje składnik" in r.getMessage()]
    assert len(przyczyny) == 1
