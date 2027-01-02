"""Testy N14-1-5: wysyłka plików do kopii zdalnej, przerwana wysyłka i powtórka, potwierdzenie i odczyt wyniku.

Sieć idzie przez atrapę portu. Dane firmy są fikcyjne.
"""

from __future__ import annotations

import io
import json
import sys
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen import usluga_kopie
from eliczydlo.moduly.rdzen import usluga_wysylka_plikow as wysylka
from eliczydlo.moduly.rdzen.baza_kopie import wysylki_celow
from eliczydlo.moduly.rdzen.dane import OpodatkowanieNowejFirmy, WyslijKopie, ZalozFirme
from eliczydlo.moduly.rdzen.dane_kopie import PokazKopie
from eliczydlo.moduly.rdzen.dane_wysylka_plikow import WyslijKopiePotwierdzona, WyslijPliki
from eliczydlo.operacje.cli import KOD_ODMOWA, KOD_OK, main
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import CelKopii, PortKopiiZdalnej
from eliczydlo.silnik.potwierdzenie import skrot
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, kontekst_testowy
from tests.atrapy.porty import AtrapaKopiiZdalnej, atrapy_portow
from tests.silnik.przepisy_testowe import PrzepisyTestowe

NIP = "1234563218"
ZEGAR_WYSYLKI = datetime(2027, 3, 31, 10, 0, tzinfo=WARSZAWA)
ZEGAR_ZALOZENIA = Zegar(datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
KATALOGI = ("biezace", "eksport", "zalaczniki")


@pytest.fixture(autouse=True)
def gotowe_moduly(monkeypatch: pytest.MonkeyPatch) -> None:
    # Każdy test zakłada firmę usługą, a produkcyjna lista GOTOWE jest pusta
    podmien_gotowe(monkeypatch)


@dataclass
class _Zerwij:
    """Port, który zrywa połączenie przy katalogu o podanej nazwie. Udane wywołania zapisuje."""

    zerwij_na: str | None = None
    wywolania: list[str] = field(default_factory=list)

    def wyslij_katalog(
        self, cel: CelKopii, lokalny: Path, zdalny: str, *, limit_s: int, tylko: str | None = None
    ) -> None:
        if self.zerwij_na is not None and zdalny.endswith(f"/{self.zerwij_na}"):
            raise OSError("połączenie z celem zerwane")
        self.wywolania.append(zdalny)


class _BazaDojdziePlikiPrzerwane:
    """Baza przechodzi, a wysyłka plików zostaje przerwana jak Ctrl+C."""

    def wyslij_katalog(
        self, cel: CelKopii, lokalny: Path, zdalny: str, *, limit_s: int, tylko: str | None = None
    ) -> None:
        if not zdalny.endswith("/db"):
            raise KeyboardInterrupt


def test_przerwana_wysylka_plikow_pokazuje_uwage_na_liscie_kopii(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, port=_BazaDojdziePlikiPrzerwane())
    with pytest.raises(KeyboardInterrupt):
        wysylka.wyslij_kopie_i_pliki(k, WyslijKopie())

    # Nie wiadomo, które katalogi doszyły, więc lista kopii to mówi, tak jak przy przerwanej wysyłce bazy.
    assert (
        "Ostatnia wysyłka plików została przerwana, więc nie wiadomo, które katalogi doszły do celów. Wyślij pliki ponownie."
        in usluga_kopie.kopie(k, PokazKopie()).uwagi
    )
    k.conn.close()


def test_udana_wysylka_plikow_nie_pokazuje_uwagi_na_liscie_kopii(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    wysylka.wyslij_kopie_i_pliki(k, WyslijKopie())
    assert all("przerwana" not in uwaga for uwaga in usluga_kopie.kopie(k, PokazKopie()).uwagi)
    k.conn.close()


def _cel(nazwa: str, *, szyfrowanie: str = "true", aktywny: str = "true") -> str:
    return (
        "[[backup.cele]]\n"
        f'nazwa = "{nazwa}"\n'
        f'sciezka = "remote-{nazwa}:"\n'
        f"szyfrowanie_wymagane = {szyfrowanie}\n"
        f"aktywny = {aktywny}\n\n"
    )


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
    *,
    port: PortKopiiZdalnej | None = None,
    cele: str = _cel("gdrive"),
    klucze: tuple[str, ...] = ("biezace", "eksport"),
    na_dysku: tuple[str, ...] = KATALOGI,
) -> Kontekst:
    """Zakłada fikcyjną firmę z atrapą portu. `klucze` to wpisy `[sciezki]`, `na_dysku` to katalogi, które istnieją."""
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
    wpisy = "".join(f'{klucz} = "{klucz}"\n' for klucz in klucze)
    tekst = config.read_text(encoding="utf-8").replace("[sciezki]\n", f"[sciezki]\n{wpisy}", 1)
    config.write_text(tekst + cele, encoding="utf-8")
    for nazwa in na_dysku:
        katalog = config.parent / nazwa
        katalog.mkdir()
        (katalog / "a.txt").write_bytes(b"abc")
        (katalog / "b.txt").write_bytes(b"abc")
    conn = otworz(config.parent / NAZWA_NOWEJ_BAZY)
    return replace(
        kontekst_testowy(conn),
        config=config,
        zegar=Zegar(staly=ZEGAR_WYSYLKI),
        porty=atrapy_portow(kopia_zdalna=AtrapaKopiiZdalnej() if port is None else port),
    )


def _wysylki(k: Kontekst) -> list[tuple[str | None, int]]:
    """Wpisy WYSYLKA w kolejności zapisu: nazwa pliku i czy udane."""
    return [
        (wiersz[0], wiersz[1])
        for wiersz in k.conn.execute("SELECT nazwa_pliku, udane FROM kopia_zapasowa WHERE rodzaj = 'wysylka' ORDER BY id")
    ]


def _operacje_plikow(k: Kontekst) -> list[str]:
    return [wpis.operacja for wpis in dziennik.wpisy_polecenia(k.conn, ID_POLECENIA_TESTOWY) if "pliki" in wpis.operacja]


def _szczegoly_plikow(k: Kontekst) -> list[str]:
    wiersze = k.conn.execute("SELECT szczegoly FROM kopia_zapasowa WHERE rodzaj = 'wysylka' AND nazwa_pliku IS NULL")
    return [wiersz[0] for wiersz in wiersze]


def _liczba_zrzutow(k: Kontekst) -> int:
    wiersz: tuple[int] = k.conn.execute("SELECT count(*) FROM kopia_zapasowa WHERE rodzaj = 'zrzut'").fetchone()
    return wiersz[0]


def _srodowisko_cli(tmp_path: Path, port: PortKopiiZdalnej) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=(rdzen_operacje,)),
        zegar=Zegar(staly=ZEGAR_WYSYLKI),
        porty=lambda config: atrapy_portow(kopia_zdalna=port),
        nowe_id=lambda: ID_POLECENIA_TESTOWY,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


def _cli(k: Kontekst, sr: Srodowisko, *argumenty: str) -> int:
    return main(["rdzen", *argumenty, "--config", str(k.config), "--id-polecenia", ID_POLECENIA_TESTOWY], sr)


# W1-W4: limit czasu z bajtów przy 256 KiB/s, w górę, nie mniej niż 300 s.
@pytest.mark.parametrize(
    ("bajtow", "limit"),
    [
        pytest.param(78_643_199, 300, id="W1-299-99-w-gore-300"),
        pytest.param(78_643_200, 300, id="W2-dokladnie-300"),
        pytest.param(78_643_201, 301, id="W3-ponad-300"),
        pytest.param(2_147_483_648, 8192, id="W4-2-GiB"),
    ],
)
def test_limit_wysylki_s_zaokragla_w_gore(bajtow: int, limit: int) -> None:
    assert wysylka.limit_wysylki_s(bajtow) == limit


# W5: dwa cele i trzy katalogi to sześć wysyłek, każda ze ścieżką zdalną z NIP.
def test_w5_dwa_cele_i_trzy_katalogi_daja_szesc_wysylek_z_nip(tmp_path: Path) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port, cele=_cel("gdrive") + _cel("drugi"))
    wynik = wysylka.wyslij_pliki(k, WyslijPliki())
    assert len(port.wywolania) == 6
    assert sorted((w.cel.nazwa, w.zdalny) for w in port.wywolania) == sorted(
        (cel, f"{NIP}/{katalog}") for cel in ("gdrive", "drugi") for katalog in KATALOGI
    )
    assert wynik.pominiete == ()
    k.conn.close()


# W6: bez katalogu załączników dwie wysyłki na cel i załączniki w pominiętych.
def test_w6_brak_zalacznikow_daje_dwie_wysylki_i_pomija_zalaczniki(tmp_path: Path) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port, klucze=("biezace", "eksport"), na_dysku=("biezace", "eksport"))
    wynik = wysylka.wyslij_pliki(k, WyslijPliki())
    assert len(port.wywolania) == 2
    assert wynik.pominiete == ("zalaczniki",)
    k.conn.close()


# Config firmy nie ma klucza zalaczniki, a załączniki leżą obok bazy, więc idą do kopii z katalogu bazy.
def test_zalaczniki_obok_bazy_ida_do_kopii_bez_klucza_w_configu(tmp_path: Path) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port)
    wynik = wysylka.wyslij_pliki(k, WyslijPliki())
    assert tuple(wyslany.katalog for wyslany in wynik.wyslane) == ("biezace", "eksport", "zalaczniki")
    assert wynik.pominiete == ()
    assert len(port.wywolania) == 3
    k.conn.close()


# W7: katalog z configu, którego nie ma na dysku, i brak klucza w `[sciezki]` odmawiają przed wysyłką.
def test_w7_brak_katalogu_biezace_odmawia_przed_wysylka(tmp_path: Path) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port, na_dysku=("eksport", "zalaczniki"))
    with pytest.raises(Odmowa) as blad:
        wysylka.wyslij_pliki(k, WyslijPliki())
    assert blad.value.kod == "rdzen.kopia_brak_katalogu"
    assert port.wywolania == []
    k.conn.close()


def test_w7_brak_klucza_eksport_odmawia_przed_wysylka(tmp_path: Path) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port, klucze=("biezace",), na_dysku=("biezace", "zalaczniki"))
    with pytest.raises(Odmowa) as blad:
        wysylka.wyslij_pliki(k, WyslijPliki())
    assert blad.value.kod == "rdzen.kopia_brak_klucza"
    assert port.wywolania == []
    k.conn.close()


# W8: drugi cel bez szyfrowania zatrzymuje wysyłkę tą samą odmową co kopia bazy.
def test_w8_cel_bez_szyfrowania_odmawia_bez_wysylek(tmp_path: Path) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port, cele=_cel("gdrive") + _cel("drugi", szyfrowanie="false"))
    with pytest.raises(Odmowa) as blad:
        wysylka.wyslij_pliki(k, WyslijPliki())
    assert blad.value.kod == "rdzen.cel_bez_szyfrowania"
    assert port.wywolania == []
    k.conn.close()


# W9: przerwanie na trzecim katalogu zgłasza `rdzen.kopia_przerwana` z dwoma wysłanymi i zapisuje nieudany wpis.
def test_w9_przerwanie_na_trzecim_katalogu_zapisuje_liste_wyslanych(tmp_path: Path) -> None:
    port = _Zerwij(zerwij_na="zalaczniki")
    k = _kontekst(tmp_path, port=port)
    with pytest.raises(Odmowa) as blad:
        wysylka.wyslij_pliki(k, WyslijPliki())
    assert blad.value.kod == "rdzen.kopia_przerwana"
    assert blad.value.komunikat == "Wysyłka przerwana. Wysłano: gdrive/biezace, gdrive/eksport."
    assert port.wywolania == [f"{NIP}/biezace", f"{NIP}/eksport"]
    assert _wysylki(k) == [(None, 0)]
    assert json.loads(_szczegoly_plikow(k)[0]) == ["gdrive/biezace", "gdrive/eksport"]
    assert _operacje_plikow(k) == ["rdzen.pliki_wyslij_zamiar", "rdzen.pliki_wyslij_wynik"]
    k.conn.close()


# Przerwana wysyłka i powtórka: następny bieg wysyła wszystkie katalogi, a wpis sukcesu zostaje obok nieudanego.
def test_powtorka_po_przerwaniu_wysyla_katalogi_ponownie_i_zapisuje_sukces(tmp_path: Path) -> None:
    port = _Zerwij(zerwij_na="zalaczniki")
    k = _kontekst(tmp_path, port=port)
    with pytest.raises(Odmowa):
        wysylka.wyslij_pliki(k, WyslijPliki())
    port.zerwij_na = None
    wynik = wysylka.wyslij_pliki(k, WyslijPliki())
    assert port.wywolania == [f"{NIP}/biezace", f"{NIP}/eksport"] + [f"{NIP}/{katalog}" for katalog in KATALOGI]
    assert [(w.katalog, w.plikow, w.bajtow) for w in wynik.wyslane] == [
        ("biezace", 2, 6),
        ("eksport", 2, 6),
        ("zalaczniki", 2, 6),
    ]
    assert _wysylki(k) == [(None, 0), (None, 1)]
    assert wysylka.odczytaj_wynik_plikow(k, ID_POLECENIA_TESTOWY) == wynik
    k.conn.close()


# W10: baza i pliki wysłane osobno. Wynik podaje obie części.
def test_w10_zrob_kopie_i_wyslij_podaje_baze_i_pliki_osobno(tmp_path: Path) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port)
    wynik = wysylka.wyslij_kopie_i_pliki(k, WyslijKopie())
    assert wynik.pliki_odmowa is None
    assert wynik.pliki is not None
    assert [w.katalog for w in wynik.pliki.wyslane] == ["biezace", "eksport", "zalaczniki"]
    assert [w.zdalny for w in port.wywolania] == [f"{NIP}/db"] + [f"{NIP}/{katalog}" for katalog in KATALOGI]
    # Wpis plików nie ma nazwy, więc stan wysłanej bazy go nie czyta.
    assert _wysylki(k)[0][0] is not None
    assert _wysylki(k)[1][0] is None
    assert len(wysylki_celow(k.conn)) == 1
    k.conn.close()


# W11: baza wysłana, pliki przerwane. Baza zostaje, a `pliki_odmowa` niesie `rdzen.kopia_przerwana`.
def test_w11_przerwanie_plikow_zostawia_wyslana_baze(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, port=_Zerwij(zerwij_na="eksport"))
    wynik = wysylka.wyslij_kopie_i_pliki(k, WyslijKopie())
    assert wynik.pliki is None
    assert wynik.pliki_odmowa is not None
    assert wynik.pliki_odmowa.kod == "rdzen.kopia_przerwana"
    assert _wysylki(k)[0][1] == 1
    k.conn.close()


def test_w11_cli_przerwanie_plikow_konczy_sie_kodem_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    port = _Zerwij(zerwij_na="eksport")
    k = _kontekst(tmp_path, port=port)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    kod = _cli(k, _srodowisko_cli(tmp_path, port), "kopia-wyslij", "--raz-dziennie", "tak")
    assert kod == KOD_ODMOWA
    assert _wysylki(k)[0][1] == 1
    k.conn.close()


# W12: podane `kopia_id` wysyła tylko bazę. Pola plików są puste.
def test_w12_podane_kopia_id_wysyla_tylko_baze(tmp_path: Path) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port)
    kopia = usluga.zrob_kopie_teraz(k)
    wynik = wysylka.wyslij_kopie_i_pliki(k, WyslijKopie(kopia_id=kopia.id))
    assert wynik.pliki is None
    assert wynik.pliki_odmowa is None
    assert [w.zdalny for w in port.wywolania] == [f"{NIP}/db"]
    k.conn.close()


# W13: lista kopii przy jednym celu i trzech katalogach wymienia cel i katalogi.
def test_w13_lista_kopii_wymienia_cel_i_katalogi(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    stan = usluga_kopie.kopie(k, PokazKopie())
    assert "Wysyłka obejmie bazę i katalogi: biezace, eksport, zalaczniki. Cel: gdrive." in stan.uwagi
    k.conn.close()


# W14: przed potwierdzeniem podgląd pokazuje cele, bez wysyłki i bez nowej kopii.
def test_w14_podglad_kopii_pokazuje_cele_i_nie_wysyla(tmp_path: Path) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port)
    podglad = usluga_kopie.podglad_wyslij_kopie(k, WyslijKopiePotwierdzona())
    assert podglad.kopia == "nowa kopia"
    assert podglad.sha256 == ""
    assert podglad.cele == "gdrive"
    assert podglad.katalogi == "biezace, eksport, zalaczniki"
    assert port.wywolania == []
    assert _liczba_zrzutow(k) == 0
    with pytest.raises(Odmowa) as blad:
        usluga_kopie.wyslij_kopie_potwierdzona(k, WyslijKopiePotwierdzona())
    assert blad.value.kod == "potwierdzenie.brak"
    assert port.wywolania == []
    assert _liczba_zrzutow(k) == 0
    k.conn.close()


def test_w14_operacja_wysylki_kopii_ma_potwierdzenie_i_menu_41() -> None:
    operacja = next(op for op in rdzen_operacje.OPERACJE if op.klucz == "rdzen.kopia_wyslij_potwierdz")
    assert operacja.skutek is Skutek.SIEC
    assert operacja.potwierdzenie is not None
    assert operacja.menu is not None
    assert operacja.menu.kolejnosc == 41
    assert operacja.odczytaj_wynik is not None
    wyslij = next(op for op in rdzen_operacje.OPERACJE if op.klucz == "rdzen.kopia_wyslij")
    assert wyslij.potwierdzenie is None
    assert wyslij.menu is None


# W15: pliki po potwierdzeniu idą do trzech katalogów.
def test_w15_pliki_potwierdzone_wysylaja_trzy_katalogi(tmp_path: Path) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port)
    podglad = wysylka.podglad_wyslij_pliki(k, WyslijPliki())
    k = replace(k, potwierdzony_podglad=skrot(podglad))
    wynik = wysylka.wyslij_pliki_potwierdzone(k, WyslijPliki())
    assert len(port.wywolania) == 3
    assert len(wynik.wyslane) == 3
    k.conn.close()


# W15: zmieniony cel w configu po podglądzie odmawia i nic nie wysyła.
def test_w15_zmieniony_cel_po_podgladzie_odmawia_bez_wysylek(tmp_path: Path) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port)
    potwierdzony = skrot(wysylka.podglad_wyslij_pliki(k, WyslijPliki()))
    config = k.config
    config.write_text(config.read_text(encoding="utf-8").replace('nazwa = "gdrive"', 'nazwa = "inny"'), encoding="utf-8")
    k = replace(k, potwierdzony_podglad=potwierdzony)
    with pytest.raises(Odmowa) as blad:
        wysylka.wyslij_pliki_potwierdzone(k, WyslijPliki())
    assert blad.value.kod == "potwierdzenie.nieaktualne"
    assert port.wywolania == []
    k.conn.close()


# W16: `rdzen kopia-wyslij --raz-dziennie tak` bez terminala wysyła bazę i pliki, kod 0, bez pytania.
def test_w16_kopia_wyslij_z_cli_wysyla_baze_i_pliki_bez_pytan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    kod = _cli(k, _srodowisko_cli(tmp_path, port), "kopia-wyslij", "--raz-dziennie", "tak")
    assert kod == KOD_OK
    assert len(port.wywolania) == 4
    assert _operacje_plikow(k) == ["rdzen.pliki_wyslij_zamiar", "rdzen.pliki_wyslij_wynik"]
    k.conn.close()


# W17: `rdzen pliki-wyslij` bez terminala i bez `--potwierdzam` pokazuje podgląd, kod 1, zero wysyłek.
def test_w17_pliki_wyslij_bez_potwierdzenia_pokazuje_podglad(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    port = AtrapaKopiiZdalnej()
    k = _kontekst(tmp_path, port=port)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    kod = _cli(k, _srodowisko_cli(tmp_path, port), "pliki-wyslij")
    assert kod == KOD_ODMOWA
    assert port.wywolania == []
    k.conn.close()


def test_odczyt_wyniku_kopii_po_numerze_polecenia_oddaje_baze_i_pliki(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    wynik = wysylka.wyslij_kopie_i_pliki(k, WyslijKopie())
    assert usluga_kopie.odczytaj_wynik_kopii(k, ID_POLECENIA_TESTOWY) == wynik
    k.conn.close()


def test_odczyt_wyniku_kopii_po_przerwaniu_oddaje_odmowe_plikow(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, port=_Zerwij(zerwij_na="eksport"))
    wynik = wysylka.wyslij_kopie_i_pliki(k, WyslijKopie())
    odczyt = usluga_kopie.odczytaj_wynik_kopii(k, ID_POLECENIA_TESTOWY)
    assert odczyt is not None
    assert odczyt.pliki_odmowa == wynik.pliki_odmowa
    k.conn.close()


def test_odczyt_wyniku_bez_wpisu_nie_zna_wyniku(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    assert wysylka.odczytaj_wynik_plikow(k, ID_POLECENIA_TESTOWY) is None
    assert usluga_kopie.odczytaj_wynik_kopii(k, ID_POLECENIA_TESTOWY) is None
    k.conn.close()


def test_kopia_bez_sciezki_biezace_nie_wyglada_na_wykonana(tmp_path: Path) -> None:
    # Przypadek z recenzji r060: kopia bez numeru, a w configu nie ma `[sciezki] biezace`. Baza idzie do celu,
    # pliki odmawiają przed zamiarem, więc odczyt wyniku ma oddać odmowę z kodem, a nie wykonanie.
    k = _kontekst(tmp_path, klucze=("eksport",))
    wynik = wysylka.wyslij_kopie_i_pliki(k, WyslijKopie())
    assert wynik.pliki is None
    assert wynik.pliki_odmowa is not None
    assert wynik.pliki_odmowa.kod == "rdzen.kopia_brak_klucza"
    odczyt = usluga_kopie.odczytaj_wynik_kopii(k, ID_POLECENIA_TESTOWY)
    assert odczyt is not None
    assert odczyt.pliki is None
    assert odczyt.pliki_odmowa == wynik.pliki_odmowa
    k.conn.close()


def test_przerwane_pliki_po_zamiarze_nie_wygladaja_na_wykonane(tmp_path: Path) -> None:
    # Wyjątek spoza OSError zostawia zamiar bez wyniku. Odczyt musi to oddać jako przerwanie.
    k = _kontekst(tmp_path, port=_BazaDojdziePlikiPrzerwane())
    with pytest.raises(KeyboardInterrupt):
        wysylka.wyslij_kopie_i_pliki(k, WyslijKopie())
    odczyt = usluga_kopie.odczytaj_wynik_kopii(k, ID_POLECENIA_TESTOWY)
    assert odczyt is not None
    assert odczyt.pliki is None
    assert odczyt.pliki_odmowa is not None
    assert odczyt.pliki_odmowa.kod == "rdzen.kopia_przerwana"
    k.conn.close()


def test_operacja_pliki_wyslij_ma_potwierdzenie_i_menu_42() -> None:
    operacja = next(op for op in rdzen_operacje.OPERACJE if op.klucz == "rdzen.pliki_wyslij")
    assert operacja.skutek is Skutek.SIEC
    assert operacja.potwierdzenie is not None
    assert operacja.menu is not None
    assert operacja.menu.kolejnosc == 42
    assert operacja.stan_wyniku is not None
    assert operacja.odczytaj_wynik is not None
