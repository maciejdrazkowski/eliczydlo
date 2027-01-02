"""Testy listy kopii: wpisy bez plików, pliki bez wpisów, cele wysyłki i blokady czynności.

Przykłady C6, C7, C10 do C14 z pliku przykładów planu, dane fikcyjne, bez sieci i bez prawdziwej bazy.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.baza import ostatnia_kopia, zapisz_wpis_kopii_w_transakcji
from eliczydlo.moduly.rdzen.baza_kopie import ostatnia_proba_kopii
from eliczydlo.moduly.rdzen.dane import OpodatkowanieNowejFirmy, RodzajKopii, WpisKopii, WyslijKopie, ZalozFirme
from eliczydlo.moduly.rdzen.dane_kopie import PokazKopie, StanKopii, WierszKopii
from eliczydlo.moduly.rdzen.usluga_kopie import kopie, wysylka_kopii_wymagana
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import CelKopii, PortKopiiZdalnej, Porty
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.kontekst import kontekst_testowy
from tests.atrapy.porty import atrapy_portow
from tests.silnik.przepisy_testowe import PrzepisyTestowe

NIP = "1234563218"
ZEGAR_ZALOZENIA = Zegar(datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
ZEGAR_LISTY = datetime(2027, 3, 31, 10, 0, tzinfo=WARSZAWA)
BRAK_CELU = "W config.toml nie ma celu wysyłki."
OBEJMIE = "Wysyłka obejmie bazę i katalogi: biezace, eksport. Cel: google-drive."


@pytest.fixture(autouse=True)
def gotowe_moduly(monkeypatch: pytest.MonkeyPatch) -> None:
    # Każdy test zakłada firmę usługą, a produkcyjna lista GOTOWE jest pusta
    podmien_gotowe(monkeypatch)


def _cel(nazwa: str, *, szyfrowanie: str = "true", aktywny: str = "true") -> str:
    return (
        "[[backup.cele]]\n"
        f'nazwa = "{nazwa}"\n'
        f'sciezka = "remote-{nazwa}:"\n'
        f"szyfrowanie_wymagane = {szyfrowanie}\n"
        f"aktywny = {aktywny}\n\n"
    )


@dataclass
class _PierwszyDojdzie:
    """Pierwszy cel przyjmuje kopię, drugi zgłasza błąd połączenia."""

    def wyslij_katalog(
        self, cel: CelKopii, lokalny: Path, zdalny: str, *, limit_s: int, tylko: str | None = None
    ) -> None:
        if cel.nazwa == "drugi":
            raise OSError("brak połączenia z drugim celem")


def _program(katalog_danych: Path) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog_danych,
        config=None,
        zegar=ZEGAR_ZALOZENIA,
        przepisy=PrzepisyTestowe(),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia=None,
    )


def _kontekst(
    tmp_path: Path,
    cele: str = _cel("google-drive"),
    kopia_zdalna: PortKopiiZdalnej | None = None,
) -> Kontekst:
    """Zakłada fikcyjną firmę, dopisuje do configu cele i zwraca kontekst z atrapą portu."""
    zalozona = usluga.firma_zaloz(
        _program(tmp_path),
        ZalozFirme(
            nip=NIP,
            nazwa="Firma przykładowa",
            forma=Forma.JDG,
            opodatkowanie=OpodatkowanieNowejFirmy.SKALA,
            vat=StatusVat.ZWOLNIONY,
            data_rozpoczecia=date(2027, 1, 1),
            katalog=str(tmp_path / "firma"),
        ),
    )
    config = Path(zalozona.config)
    # Firma ma katalogi, które idą do kopii, bo inaczej lista dopisuje uwagę o błędzie konfiguracji zamiast kopii.
    for katalog in ("biezace", "eksport"):
        (config.parent / katalog).mkdir()
    tresc = config.read_text(encoding="utf-8").replace(
        "[sciezki]\n", '[sciezki]\nbiezace = "biezace"\neksport = "eksport"\n', 1
    )
    config.write_text(tresc, encoding="utf-8")
    with config.open("a", encoding="utf-8") as plik:
        plik.write(cele)
    conn = otworz(config.parent / NAZWA_NOWEJ_BAZY)
    return replace(
        kontekst_testowy(conn),
        config=config,
        zegar=Zegar(staly=ZEGAR_LISTY),
        porty=atrapy_portow(kopia_zdalna=kopia_zdalna),
    )


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    kontekst = _kontekst(tmp_path)
    yield kontekst
    kontekst.conn.close()


def _katalog(k: Kontekst) -> Path:
    return k.config.parent / "kopie-ksiag"


def _kopia_z_dnia(k: Kontekst, dzien: date) -> WpisKopii:
    chwila = datetime(dzien.year, dzien.month, dzien.day, 10, 0, tzinfo=WARSZAWA)
    return usluga.zrob_kopie_teraz(replace(k, zegar=Zegar(staly=chwila)))


def _nazwa(wpis: WpisKopii) -> str:
    assert wpis.nazwa_pliku is not None
    return wpis.nazwa_pliku


def _jedyny_wiersz(stan: StanKopii) -> WierszKopii:
    [wiersz] = stan.wiersze
    return wiersz


def _wpisz(k: Kontekst, rodzaj: RodzajKopii, dzien: date, *, udane: bool) -> None:
    chwila = datetime(dzien.year, dzien.month, dzien.day, 10, 0, tzinfo=WARSZAWA)
    with transakcja(k.conn):
        zapisz_wpis_kopii_w_transakcji(
            replace(k, zegar=Zegar(staly=chwila)),
            rodzaj,
            udane,
            nazwa_pliku=None,
            sha256=None,
            rozmiar=None,
            lokalizacja=None,
            szczegoly=None,
        )


# C6: wpis bez pliku na dysku


def test_wpis_bez_pliku_nie_jest_na_dysku_i_wysylka_zablokowana_brakiem_na_dysku(k: Kontekst) -> None:
    wpis = _kopia_z_dnia(k, date(2027, 3, 31))
    (_katalog(k) / _nazwa(wpis)).unlink()

    wiersz = _jedyny_wiersz(kopie(k, PokazKopie()))

    assert wiersz.id == wpis.id
    assert wiersz.nazwa == _nazwa(wpis)
    assert wiersz.na_dysku is False
    assert wiersz.powod_blokady == "Tej kopii nie ma już na dysku."


# C7: plik bez wpisu


def test_plik_bez_wpisu_ma_ujemny_numer_uwage_z_nazwa_i_blokade(k: Kontekst) -> None:
    wpis = _kopia_z_dnia(k, date(2027, 3, 31))
    nazwa_obca = "ksiegi-kopia-2027-03-01T10-00-00-000000Z.sqlite"
    shutil.copyfile(_katalog(k) / _nazwa(wpis), _katalog(k) / nazwa_obca)

    stan = kopie(k, PokazKopie())

    obcy = next(wiersz for wiersz in stan.wiersze if wiersz.nazwa == nazwa_obca)
    assert obcy.id < 0
    assert obcy.na_dysku is True
    assert obcy.powod_blokady == "Ta kopia nie ma wpisu w księgach."
    assert stan.uwagi == (OBEJMIE, f"Kopia {nazwa_obca} nie ma wpisu w księgach.")


# C10: ostatnia próba i ostatnia kopia


def test_ostatnia_proba_oddaje_nieudana_a_ostatnia_kopia_udana(k: Kontekst) -> None:
    _wpisz(k, RodzajKopii.ODTWORZENIE, date(2027, 3, 10), udane=True)
    _wpisz(k, RodzajKopii.ODTWORZENIE, date(2027, 3, 20), udane=False)

    proba = ostatnia_proba_kopii(k, RodzajKopii.ODTWORZENIE)
    udana = ostatnia_kopia(k, RodzajKopii.ODTWORZENIE)

    assert proba is not None
    assert proba.udane is False
    assert proba.wykonano.date() == date(2027, 3, 20)
    assert udana is not None
    assert udana.wykonano.date() == date(2027, 3, 10)
    ostatnie = kopie(k, PokazKopie()).ostatnie_odtworzenie
    assert ostatnie is not None
    assert ostatnie.date() == date(2027, 3, 10)


# C11: brak wpisów wysyłki


def test_brak_wpisow_wysylki_daje_none(k: Kontekst) -> None:
    _kopia_z_dnia(k, date(2027, 3, 31))

    assert ostatnia_proba_kopii(k, RodzajKopii.WYSYLKA) is None


# C12: cele w configu


@pytest.mark.parametrize(
    ("cele", "oczekiwane"),
    [
        ("", False),
        (_cel("wylaczony", aktywny="false"), False),
        (_cel("aktywny"), True),
    ],
    ids=["bez celu", "z jednym nieaktywnym", "z jednym aktywnym"],
)
def test_wysylka_wymagana_tylko_gdy_jest_aktywny_cel(tmp_path: Path, cele: str, oczekiwane: bool) -> None:
    k = _kontekst(tmp_path, cele)
    try:
        assert wysylka_kopii_wymagana(k) is oczekiwane
    finally:
        k.conn.close()


# C13: brak celu, jedna kopia


def test_lista_bez_celu_pokazuje_kopie_i_powod_braku_celu(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, cele="")
    try:
        wpis = _kopia_z_dnia(k, date(2027, 3, 31))

        stan = kopie(k, PokazKopie())

        assert stan.powod_blokady_wysylki == BRAK_CELU
        wiersz = _jedyny_wiersz(stan)
        assert wiersz.nazwa == _nazwa(wpis)
        assert wiersz.powod_blokady == BRAK_CELU
    finally:
        k.conn.close()


# C14: wysłana do obu celów albo do jednego z dwóch


def test_kopia_wyslana_do_obu_celow_ma_zablokowana_czynnosc(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, _cel("pierwszy") + _cel("drugi"))
    try:
        wpis = _kopia_z_dnia(k, date(2027, 3, 30))
        wynik = usluga.wyslij_kopie(k, WyslijKopie(kopia_id=wpis.id))

        wiersz = _jedyny_wiersz(kopie(k, PokazKopie()))

        assert wynik.cele == ("pierwszy", "drugi")
        assert wiersz.wyslano == "pierwszy, drugi"
        assert wiersz.powod_blokady == "Ta kopia jest już wysłana."
    finally:
        k.conn.close()


def test_kopia_wyslana_do_jednego_z_dwoch_celow_ma_dostepna_czynnosc(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, _cel("pierwszy") + _cel("drugi"), kopia_zdalna=_PierwszyDojdzie())
    try:
        wpis = _kopia_z_dnia(k, date(2027, 3, 30))
        with pytest.raises(Odmowa) as blad:
            usluga.wyslij_kopie(k, WyslijKopie(kopia_id=wpis.id))
        assert blad.value.kod == "rdzen.wysylka_nieudana"

        wiersz = _jedyny_wiersz(kopie(k, PokazKopie()))

        assert wiersz.wyslano == "pierwszy"
        assert wiersz.powod_blokady == ""
    finally:
        k.conn.close()


# Przyjęcia bez numeru z przykładów


def test_zgloszony_blad_sha256_nie_psuje_listy(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _kopia_z_dnia(k, date(2027, 3, 31))

    def zgloszenie(plik: Path) -> str:
        raise RuntimeError("SHA-256 niedostępne w teście")

    monkeypatch.setattr(usluga, "_sha256", zgloszenie)

    wiersz = _jedyny_wiersz(kopie(k, PokazKopie()))

    assert wiersz.na_dysku is True


def test_lista_z_zabronionymi_portami_oddaje_stan(k: Kontekst) -> None:
    wpis = _kopia_z_dnia(k, date(2027, 3, 31))
    bez_sieci = replace(k, porty=Porty.zabronione())

    stan = kopie(bez_sieci, PokazKopie())

    assert _jedyny_wiersz(stan).nazwa == _nazwa(wpis)


def test_tysiac_wpisow_daje_jedno_zapytanie_z_limit_1(k: Kontekst) -> None:
    with transakcja(k.conn):
        for _ in range(1000):
            zapisz_wpis_kopii_w_transakcji(
                k,
                RodzajKopii.WYSYLKA,
                False,
                nazwa_pliku=None,
                sha256=None,
                rozmiar=None,
                lokalizacja=None,
                szczegoly=None,
            )
    najnowszy: tuple[int] = k.conn.execute("SELECT max(id) FROM kopia_zapasowa").fetchone()

    zapytania: list[str] = []
    k.conn.set_trace_callback(zapytania.append)
    try:
        proba = ostatnia_proba_kopii(k, RodzajKopii.WYSYLKA)
    finally:
        k.conn.set_trace_callback(None)

    assert proba is not None
    assert proba.id == najnowszy[0]
    assert len(zapytania) == 1
    assert "LIMIT 1" in zapytania[0]


def test_przy_zadnej_kopii_lista_jest_pusta(k: Kontekst) -> None:
    assert kopie(k, PokazKopie()) == StanKopii(
        wiersze=(), uwagi=(OBEJMIE,), ostatnie_odtworzenie=None, powod_blokady_wysylki=""
    )
