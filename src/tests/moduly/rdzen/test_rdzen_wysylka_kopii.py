"""Testy RDZEN-2: wysyłka kopii przez port, odmowy przed wysyłką, retencja i dziennik wysyłki."""

from __future__ import annotations

import io
import sys
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import usluga, usluga_kopie
from eliczydlo.moduly.rdzen.baza import ostatnia_kopia
from eliczydlo.moduly.rdzen.dane import (
    OpodatkowanieNowejFirmy,
    RodzajKopii,
    WpisKopii,
    WyslijKopie,
    ZalozFirme,
)
from eliczydlo.moduly.rdzen.dane_kopie import PokazKopie
from eliczydlo.operacje.cli import KOD_ODMOWA, KOD_OK, main
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.kopia import kopie
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import CelKopii, PortKopiiZdalnej, Porty
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, kontekst_testowy
from tests.atrapy.porty import AtrapaKopiiZdalnej, atrapy_portow
from tests.silnik.przepisy_testowe import PrzepisyTestowe
from eliczydlo.silnik.baza import otworz

NIP = "1234563218"
ZEGAR_ZALOZENIA = Zegar(datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
ZEGAR_WYSYLKI = datetime(2027, 3, 31, 10, 0, tzinfo=WARSZAWA)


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


class _PrzerwanaWysylka:
    """Port, który proces przerywa w połowie wysyłki, jak zabicie programu albo Ctrl+C."""

    def wyslij_katalog(
        self, cel: CelKopii, lokalny: Path, zdalny: str, *, limit_s: int, tylko: str | None = None
    ) -> None:
        raise KeyboardInterrupt


class _NieZgodzil(Exception):
    """Wyjątek z `przy_zamiarze`, który ma cofnąć wysyłkę przed kopią."""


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
    with config.open("a", encoding="utf-8") as plik:
        plik.write(cele)
    conn = otworz(config.parent / NAZWA_NOWEJ_BAZY)
    return replace(
        kontekst_testowy(conn),
        config=config,
        zegar=Zegar(staly=ZEGAR_WYSYLKI),
        porty=atrapy_portow(kopia_zdalna=kopia_zdalna),
    )


def _atrapa(k: Kontekst) -> AtrapaKopiiZdalnej:
    port = k.porty.kopia_zdalna
    assert isinstance(port, AtrapaKopiiZdalnej)
    return port


def _katalog(k: Kontekst) -> Path:
    return k.config.parent / "kopie-ksiag"


def _nazwy_kopii(k: Kontekst) -> tuple[str, ...]:
    return tuple(kopia.nazwa for kopia in kopie(_katalog(k)))


def _nazwa(wpis: WpisKopii) -> str:
    assert wpis.nazwa_pliku is not None
    return wpis.nazwa_pliku


def _kopia_z_dnia(k: Kontekst, dzien: date) -> WpisKopii:
    chwila = datetime(dzien.year, dzien.month, dzien.day, 10, 0, tzinfo=WARSZAWA)
    return usluga.zrob_kopie_teraz(replace(k, zegar=Zegar(staly=chwila)))


def _zestaw_marcowy(k: Kontekst, pierwszy: date = date(2027, 3, 1)) -> WpisKopii:
    """Kopia z 1 marca i z 20 do 30 marca. Z kopią z dnia 31 marca to 13 dni z kopiami."""
    stara = _kopia_z_dnia(k, pierwszy)
    for dzien in range(20, 31):
        _kopia_z_dnia(k, date(2027, 3, dzien))
    return stara


def _liczba_wpisow(k: Kontekst, warunek: str = "1") -> int:
    wiersz: tuple[int] = k.conn.execute(f"SELECT count(*) FROM kopia_zapasowa WHERE {warunek}").fetchone()
    return wiersz[0]


def _udane_wysylki(k: Kontekst) -> list[int]:
    return [wiersz[0] for wiersz in k.conn.execute("SELECT udane FROM kopia_zapasowa WHERE rodzaj = 'wysylka'")]


def _operacje_wysylki(k: Kontekst) -> list[str]:
    return [
        wpis.operacja
        for wpis in dziennik.wpisy_polecenia(k.conn, ID_POLECENIA_TESTOWY)
        if wpis.operacja.startswith("rdzen.kopia_")
    ]


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    kontekst = _kontekst(tmp_path)
    yield kontekst
    kontekst.conn.close()


def test_cele_kopii_oddaja_tylko_aktywne_cele(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, _cel("aktywny") + _cel("wylaczony", aktywny="false"))
    assert usluga.cele_kopii(k.config) == (CelKopii(nazwa="aktywny", sciezka="remote-aktywny:", szyfrowanie_wymagane=True),)


def test_cel_bez_pola_zgloszonego_jako_odmowa_cel_zly(tmp_path: Path) -> None:
    cel_bez_aktywny = '[[backup.cele]]\nnazwa = "x"\nsciezka = "remote:"\nszyfrowanie_wymagane = true\n'
    k = _kontekst(tmp_path, cel_bez_aktywny)
    with pytest.raises(Odmowa) as blad:
        usluga.wyslij_kopie(k, WyslijKopie())
    assert blad.value.kod == "rdzen.cel_zly"
    assert _atrapa(k).wywolania == []


def test_brak_aktywnego_celu_odmawia_przed_kopia_i_portem(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, cele="")
    with pytest.raises(Odmowa) as blad:
        usluga.wyslij_kopie(k, WyslijKopie())
    assert blad.value.kod == "rdzen.cel_brak"
    assert blad.value.komunikat == "W config.toml nie ma celu wysyłki."
    assert _atrapa(k).wywolania == []
    assert _liczba_wpisow(k) == 0
    assert _nazwy_kopii(k) == ()


def test_cel_bez_szyfrowania_odmawia_przed_pierwsza_wysylka(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, _cel("otwarty", szyfrowanie="false"))
    with pytest.raises(Odmowa) as blad:
        usluga.wyslij_kopie(k, WyslijKopie())
    assert blad.value.kod == "rdzen.cel_bez_szyfrowania"
    assert _atrapa(k).wywolania == []
    assert _liczba_wpisow(k) == 0
    assert _nazwy_kopii(k) == ()


def test_wysylka_idzie_przez_port_i_zapisuje_wpis_oraz_dziennik(k: Kontekst) -> None:
    wynik = usluga.wyslij_kopie(k, WyslijKopie())

    assert wynik.cele == ("google-drive",)
    assert wynik.skasowane == ()
    assert wynik.uwagi == ()
    [wywolanie] = _atrapa(k).wywolania
    assert wywolanie.cel == CelKopii(nazwa="google-drive", sciezka="remote-google-drive:", szyfrowanie_wymagane=True)
    assert wywolanie.lokalny == _katalog(k)
    assert wywolanie.zdalny == f"{NIP}/db"
    assert wywolanie.limit_s == usluga.LIMIT_WYSYLKI_S
    assert wywolanie.tylko == wynik.nazwa
    wysylka = ostatnia_kopia(k, RodzajKopii.WYSYLKA)
    assert wysylka is not None
    assert wysylka.nazwa_pliku == wynik.nazwa
    assert _operacje_wysylki(k) == ["rdzen.kopia_wyslij_zamiar", "rdzen.kopia_wyslij_wynik"]


def test_blad_wysylki_zostawia_kopie_lokalna_i_nie_zapisuje_udanej(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, kopia_zdalna=AtrapaKopiiZdalnej(blad=OSError("brak połączenia")))
    with pytest.raises(Odmowa) as blad:
        usluga.wyslij_kopie(k, WyslijKopie())
    assert blad.value.kod == "rdzen.wysylka_nieudana"
    assert "Do żadnego celu nie wysłano." in blad.value.komunikat
    assert len(_nazwy_kopii(k)) == 1
    assert ostatnia_kopia(k, RodzajKopii.WYSYLKA) is None
    assert _udane_wysylki(k) == [0]


def test_blad_drugiego_celu_podaje_co_juz_wyslano(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, _cel("pierwszy") + _cel("drugi"), kopia_zdalna=_PierwszyDojdzie())
    with pytest.raises(Odmowa) as blad:
        usluga.wyslij_kopie(k, WyslijKopie())
    assert blad.value.kod == "rdzen.wysylka_nieudana"
    assert "Już wysłano do: pierwszy." in blad.value.komunikat
    assert len(_nazwy_kopii(k)) == 1
    assert _udane_wysylki(k) == [0]


def test_przerwana_wysylka_pokazuje_wynik_nieznany_i_blokuje_kopie(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, kopia_zdalna=_PrzerwanaWysylka())
    with pytest.raises(KeyboardInterrupt):
        usluga.wyslij_kopie(k, WyslijKopie())

    # Zamiar jest w dzienniku, wyniku nie ma. Lista nie może pokazać tej kopii jako zwykłej, gotowej do wysłania.
    [wiersz] = usluga_kopie.kopie(k, PokazKopie()).wiersze
    assert wiersz.wyslano == ""
    assert wiersz.powod_blokady == (
        "Poprzednia wysyłka tej kopii została przerwana, więc nie wiadomo, czy doszła do celów. Wyślij nową kopię."
    )


def test_wyjatek_z_przy_zamiarze_nie_zostawia_kopii_ani_wpisu(k: Kontekst) -> None:
    def zamiar() -> None:
        raise _NieZgodzil()

    with pytest.raises(_NieZgodzil):
        usluga.wyslij_kopie(k, WyslijKopie(), przy_zamiarze=zamiar)
    assert _nazwy_kopii(k) == ()
    assert _liczba_wpisow(k) == 0
    assert _atrapa(k).wywolania == []


def test_przy_zamiarze_wolany_przed_kopia_gdy_nie_zgasza(k: Kontekst) -> None:
    wolano: list[str] = []

    def zamiar() -> None:
        wolano.append("zamiar")

    usluga.wyslij_kopie(k, WyslijKopie(), przy_zamiarze=zamiar)
    assert wolano == ["zamiar"]
    assert len(_nazwy_kopii(k)) == 1


def test_kopia_id_wysyla_wskazana_kopie_bez_nowej(k: Kontekst) -> None:
    wpis = _kopia_z_dnia(k, date(2027, 3, 30))

    wynik = usluga.wyslij_kopie(k, WyslijKopie(kopia_id=wpis.id))

    assert wynik.nazwa == _nazwa(wpis)
    assert _nazwy_kopii(k) == (_nazwa(wpis),)
    assert _liczba_wpisow(k, "rodzaj = 'zrzut'") == 1
    assert [w.tylko for w in _atrapa(k).wywolania] == [_nazwa(wpis)]


def test_kopia_id_bez_pliku_albo_bez_wpisu_odmawia_kopia_brak(k: Kontekst) -> None:
    wpis = _kopia_z_dnia(k, date(2027, 3, 30))
    (_katalog(k) / _nazwa(wpis)).unlink()

    with pytest.raises(Odmowa) as bez_pliku:
        usluga.wyslij_kopie(k, WyslijKopie(kopia_id=wpis.id))
    with pytest.raises(Odmowa) as bez_wpisu:
        usluga.wyslij_kopie(k, WyslijKopie(kopia_id=wpis.id + 999))

    assert bez_pliku.value.kod == "rdzen.kopia_brak"
    assert bez_wpisu.value.kod == "rdzen.kopia_brak"
    assert _atrapa(k).wywolania == []


def test_raz_dziennie_wysyla_dzisiejsza_kopie_zamiast_nowej(k: Kontekst) -> None:
    pierwsza = usluga.wyslij_kopie(k, WyslijKopie(raz_dziennie=True))
    druga = usluga.wyslij_kopie(k, WyslijKopie(raz_dziennie=True))

    assert druga.nazwa == pierwsza.nazwa
    assert len(_nazwy_kopii(k)) == 1
    assert len(_atrapa(k).wywolania) == 2


def test_bez_raz_dziennie_kazde_wywolanie_robi_nowa_kopie(k: Kontekst) -> None:
    pierwsza = usluga.wyslij_kopie(k, WyslijKopie())
    druga = usluga.wyslij_kopie(k, WyslijKopie())

    assert pierwsza.nazwa != druga.nazwa
    assert len(_nazwy_kopii(k)) == 2


def test_retencja_kasuje_dzien_spoza_okna_i_zostawia_20_marca(k: Kontekst) -> None:
    stara = _zestaw_marcowy(k)

    wynik = usluga.wyslij_kopie(k, WyslijKopie())

    assert wynik.skasowane == (_nazwa(stara),)
    assert _nazwa(stara) not in _nazwy_kopii(k)
    assert len(_nazwy_kopii(k)) == 12


def test_retencja_zostawia_2_marca_zamiast_1_marca(k: Kontekst) -> None:
    _zestaw_marcowy(k, pierwszy=date(2027, 3, 2))

    wynik = usluga.wyslij_kopie(k, WyslijKopie())

    assert wynik.skasowane == ()
    assert len(_nazwy_kopii(k)) == 13


def test_retencja_zostawia_10_najnowszych_dni_z_11_dni_stycznia(k: Kontekst) -> None:
    kopie_stycznia = [_kopia_z_dnia(k, date(2027, 1, dzien)) for dzien in range(1, 12)]

    wynik = usluga.wyslij_kopie(k, WyslijKopie(kopia_id=kopie_stycznia[-1].id))

    assert wynik.skasowane == (_nazwa(kopie_stycznia[0]),)
    assert len(_nazwy_kopii(k)) == 10


def test_retencja_nie_kasuje_nic_z_10_dni_stycznia(k: Kontekst) -> None:
    kopie_stycznia = [_kopia_z_dnia(k, date(2027, 1, dzien)) for dzien in range(1, 11)]

    wynik = usluga.wyslij_kopie(k, WyslijKopie(kopia_id=kopie_stycznia[-1].id))

    assert wynik.skasowane == ()
    assert len(_nazwy_kopii(k)) == 10


def test_retencja_nie_kasuje_ostatniej_kopii(k: Kontekst) -> None:
    jedyna = _kopia_z_dnia(k, date(2026, 1, 1))

    wynik = usluga.wyslij_kopie(k, WyslijKopie(kopia_id=jedyna.id))

    assert wynik.skasowane == ()
    assert _nazwy_kopii(k) == (_nazwa(jedyna),)


def test_retencja_nie_rusza_starych_zrzutow_w_tym_samym_katalogu(k: Kontekst) -> None:
    # Firma przeniesiona ze starego programu ma w configu katalog zrzutów starego programu. Zrzut z dawnej daty
    # nie jest kopią nowych ksiąg, więc retencja go nie kasuje i nie liczy jako kopii.
    # Katalog powstaje przy pierwszej kopii, a tu zrzut jest pierwszy, więc tworzy się go z góry.
    _katalog(k).mkdir(parents=True, exist_ok=True)
    stary = _katalog(k) / f"eliczydlo-{NIP}-20260101T100000Z.db"
    stary.write_bytes(b"zrzut starego programu")
    stara = _zestaw_marcowy(k)

    wynik = usluga.wyslij_kopie(k, WyslijKopie())

    assert wynik.skasowane == (_nazwa(stara),)
    assert stary.read_bytes() == b"zrzut starego programu"
    assert stary.name not in _nazwy_kopii(k)


def test_nieudane_kasowanie_daje_uwage_i_nie_zatrzymuje_wysylki(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    stara = _zestaw_marcowy(k)
    nazwa_starej = _nazwa(stara)
    oryginalne = Path.unlink

    def odmowa_dostepu(self: Path, missing_ok: bool = False) -> None:
        if self.name == nazwa_starej:
            raise PermissionError(13, "Odmowa dostępu", str(self))
        oryginalne(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", odmowa_dostepu)

    wynik = usluga.wyslij_kopie(k, WyslijKopie())

    assert wynik.skasowane == ()
    assert len(wynik.uwagi) == 1
    assert nazwa_starej in wynik.uwagi[0]
    assert len(_atrapa(k).wywolania) == 1
    assert nazwa_starej in _nazwy_kopii(k)


def test_kasowanie_zapisuje_zamiar_i_wynik_w_dzienniku(k: Kontekst) -> None:
    _zestaw_marcowy(k)

    usluga.wyslij_kopie(k, WyslijKopie())

    assert _operacje_wysylki(k) == [
        "rdzen.kopia_wyslij_zamiar",
        "rdzen.kopia_wyslij_wynik",
        "rdzen.kopia_skasuj_zamiar",
        "rdzen.kopia_skasuj_wynik",
    ]


def test_port_zabroniony_zglasza_blad_programu_a_nie_odmowe(tmp_path: Path) -> None:
    k = replace(_kontekst(tmp_path), porty=Porty.zabronione())
    with pytest.raises(ValueError, match="sieć jest zabroniona"):
        usluga.wyslij_kopie(k, WyslijKopie())


def test_operacja_kopia_wyslij_nie_ma_potwierdzenia_ani_menu() -> None:
    operacja = next(op for op in rdzen_operacje.OPERACJE if op.klucz == "rdzen.kopia_wyslij")
    assert operacja.skutek is Skutek.SIEC
    assert operacja.potwierdzenie is None
    assert operacja.menu is None


def _wyslij_z_cli(k: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, atrapa: AtrapaKopiiZdalnej) -> int:
    sr = Srodowisko(
        rejestr=Rejestr(moduly=(rdzen_operacje,)),
        zegar=Zegar(staly=ZEGAR_WYSYLKI),
        porty=lambda config: atrapy_portow(kopia_zdalna=atrapa),
        nowe_id=lambda: ID_POLECENIA_TESTOWY,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )
    # Timer nie ma terminala: stdin jest zamknięty, więc zgody ani hasła nie da się zapytać
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    return main(
        ["rdzen", "kopia-wyslij", "--config", str(k.config), "--id-polecenia", ID_POLECENIA_TESTOWY],
        sr,
    )


def test_kopia_wyslij_z_cli_bez_katalogow_wysyla_baze_i_odmawia_plikow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Config nowej firmy nie ma `[sciezki] biezace` ani `eksport`. Baza idzie, pliki odmawiają, a timer kończy się kodem 1.
    k = _kontekst(tmp_path)
    atrapa = AtrapaKopiiZdalnej()

    kod = _wyslij_z_cli(k, tmp_path, monkeypatch, atrapa)

    assert kod == KOD_ODMOWA
    assert len(atrapa.wywolania) == 1
    assert _udane_wysylki(k) == [1]
    assert _operacje_wysylki(k) == ["rdzen.kopia_wyslij_zamiar", "rdzen.kopia_wyslij_wynik"]
    k.conn.close()


def test_kopia_wyslij_z_cli_z_katalogami_wysyla_baze_i_pliki(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(tmp_path)
    for nazwa in ("biezace", "eksport"):
        (k.config.parent / nazwa).mkdir()
    tekst = k.config.read_text(encoding="utf-8")
    k.config.write_text(
        tekst.replace("[sciezki]\n", '[sciezki]\nbiezace = "biezace"\neksport = "eksport"\n', 1), encoding="utf-8"
    )
    atrapa = AtrapaKopiiZdalnej()

    kod = _wyslij_z_cli(k, tmp_path, monkeypatch, atrapa)

    assert kod == KOD_OK
    # Baza i dwa katalogi, po jednym wywołaniu na katalog w jedynym celu.
    assert len(atrapa.wywolania) == 3
    assert _udane_wysylki(k) == [1, 1]
    k.conn.close()
