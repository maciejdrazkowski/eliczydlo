"""Wspólne stany strony (FG-9): sprawdzenie wersji przy starcie, paski ramy i stany wysyłki.

Dane są fikcyjne. Firma powstaje prawdziwym zakładaniem w katalogu tymczasowym, a sieć zastępuje atrapa portu wydań
liczącą zapytania. Żaden test nie łączy się z GitHubem.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from eliczydlo import __version__
from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import OpodatkowanieNowejFirmy, ZalozFirme
from eliczydlo.moduly.rdzen.dane_wersja import WynikWersji
from eliczydlo.moduly.rdzen.usluga_wersja import odmowa_nieznana
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.porty import Wydanie
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import stany
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.operacje import podlacz_operacje
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Czynnosc, Odbiorca, Rama, StanWysylki, WynikWysylki
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.porty import AtrapaWydan, atrapy_portow
from tests.atrapy.srodowisko import srodowisko_bez_operacji
from tests.silnik.przepisy_testowe import PrzepisyTestowe

NIP = "1122004005"
ADRES = "http://127.0.0.1:43127"
ADRES_WYDANIA = "https://github.com/maciejdrazkowski/eliczydlo/releases/tag/v9.9.9"
KLUCZ_SESJI = "klucz-sesji-stany"
CSRF = "csrf-stany"
CO_DALEJ_LOKALNIE = "Zamknij program i uruchom nowy instalator. Kopia ksiąg powstanie przed ich aktualizacją."
ZDANIE_NOWEJ = f"Jest nowsza wersja v9.9.9. Strona wydania: {ADRES_WYDANIA}. {CO_DALEJ_LOKALNIE}"


@dataclass
class _PortLiczacy:
    """Port wydań, który liczy zapytania i oddaje odpowiedź z atrapy. Sieci nie używa."""

    odpowiedz: AtrapaWydan
    zapytan: int = 0

    def najnowsze(self) -> Wydanie:
        self.zapytan += 1
        return self.odpowiedz.najnowsze()


@dataclass(frozen=True, slots=True)
class _Ekran:
    tytul: str = ""
    wynik: WynikWysylki | None = None
    komunikat: None = None


_ODMOWA = OpisOdmowy(
    kod="faktura.nip_nabywcy",
    komunikat="Faktura nie ma NIP nabywcy.",
    co_dalej="Uzupełnij NIP nabywcy.",
    pole=None,
    przepisy=(),
)


def _szablon(szablon: str, rama: Rama | None = None, e: _Ekran | None = None) -> str:
    env = zbuduj_srodowisko(lambda: "token-stany")
    if e is None:
        return env.get_template(szablon).render(rama=rama or Rama())
    return env.get_template(szablon).render(rama=rama or Rama(), e=e)


def _ustawienia(katalog: Path, config: Path | None) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=katalog / "podmioty.toml",
        config=config,
        origin=ADRES,
        stan=None,
        zegar=Zegar(),
    )


def _firma_z_flaga(katalog: Path, monkeypatch: pytest.MonkeyPatch, flaga: str | None) -> Path:
    """Zakłada firmę fikcyjną i dopisuje do jej configu sekcję [aktualizacja] z podaną wartością TOML.

    `flaga` to None, gdy sekcji nie ma, a napis wstawiany wprost, np. `true` albo `"true"`.
    """
    dom = katalog / NIP
    zalozenie = ZalozFirme(
        nip=NIP,
        nazwa=f"Firma {NIP}",
        forma=Forma.JDG,
        opodatkowanie=OpodatkowanieNowejFirmy.SKALA,
        vat=StatusVat.ZWOLNIONY,
        data_rozpoczecia=date(2027, 1, 1),
        katalog=str(dom),
        status_cit=None,
        zaliczki_cit=None,
    )
    program = KontekstProgramu(
        katalog_danych=katalog,
        config=None,
        zegar=Zegar(datetime(2027, 1, 1, 12, 0, tzinfo=UTC)),
        przepisy=PrzepisyTestowe(),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia=None,
    )
    podmien_gotowe(monkeypatch)
    usluga.firma_zaloz(program, zalozenie)
    config = (dom / "config.toml").resolve()
    if flaga is not None:
        tekst = config.read_text(encoding="utf-8")
        assert "[aktualizacja]" not in tekst, "config nowej firmy ma już sekcję [aktualizacja]"
        config.write_text(f"{tekst}\n[aktualizacja]\nsprawdzaj_przy_starcie = {flaga}\n", encoding="utf-8")
    dopisz_firme(katalog / "podmioty.toml", WpisFirmy(id=NIP, nazwa=f"Firma {NIP}", config=config))
    return config


def _srodowisko(katalog: Path, port: _PortLiczacy) -> Srodowisko:
    return replace(
        srodowisko_bez_operacji(katalog),
        rejestr=REJESTR,
        porty=lambda _config: atrapy_portow(wydania=port),
    )


def _klient(ust: UstawieniaStrony, sr: Srodowisko) -> TestClient:
    # Sprawdzenie przy starcie idzie w `utworz`, więc sesja dokłada się dopiero po starcie
    app = utworz(ust, sr)
    podlacz_operacje(app, ust, sr)
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(
        osoba="Anna Testowa", firma_id=NIP, csrf=CSRF
    )
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(ust.tryb), KLUCZ_SESJI, domain="127.0.0.1")
    return klient


# Sprawdzenie przy starcie: odpowiedź z atrapy portu, a odpowiedź strony z prawdziwej ramy.


def test_nowsza_wersja_przy_starcie_daje_pasek_z_numerem_adresem_i_co_dalej(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _firma_z_flaga(tmp_path, monkeypatch, "true")
    port = _PortLiczacy(AtrapaWydan(wydanie=Wydanie(numer="v9.9.9", adres=ADRES_WYDANIA)))

    klient = _klient(_ustawienia(tmp_path, config), _srodowisko(tmp_path, port))
    odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 200
    assert port.zapytan == 1
    assert f'<p class="pas pas-uwaga">{ZDANIE_NOWEJ}</p>' in odpowiedz.text


@pytest.mark.parametrize("flaga", [None, "false"], ids=["brak_sekcji", "false"])
def test_wylaczone_sprawdzanie_nie_robi_zadnego_zapytania_do_sieci(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flaga: str | None
) -> None:
    config = _firma_z_flaga(tmp_path, monkeypatch, flaga)
    port = _PortLiczacy(AtrapaWydan(wydanie=Wydanie(numer="v9.9.9", adres=ADRES_WYDANIA)))

    klient = _klient(_ustawienia(tmp_path, config), _srodowisko(tmp_path, port))
    odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 200
    assert port.zapytan == 0
    assert "Jest nowsza wersja" not in odpowiedz.text
    assert f"Wersja {__version__}" in odpowiedz.text


@pytest.mark.parametrize(
    "odpowiedz",
    [
        AtrapaWydan(blad=odmowa_nieznana()),
        AtrapaWydan(wydanie=Wydanie(numer="najnowsze", adres=ADRES_WYDANIA)),
    ],
    ids=["wersja_nieznana", "wersja_nieczytelna"],
)
def test_odmowa_wersji_przy_starcie_nie_daje_paska_ani_okna_bledu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, odpowiedz: AtrapaWydan
) -> None:
    config = _firma_z_flaga(tmp_path, monkeypatch, "true")
    port = _PortLiczacy(odpowiedz)

    klient = _klient(_ustawienia(tmp_path, config), _srodowisko(tmp_path, port))
    strona = klient.get("/wiecej")

    assert strona.status_code == 200
    assert port.zapytan == 1
    assert "Jest nowsza wersja" not in strona.text
    assert "Nie udało się sprawdzić nowej wersji." not in strona.text
    assert "Błąd programu" not in strona.text


def test_zla_wartosc_flagi_to_odmowa_konfiguracji_a_nie_cicha_zgoda(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _firma_z_flaga(tmp_path, monkeypatch, '"true"')
    port = _PortLiczacy(AtrapaWydan(wydanie=Wydanie(numer="v9.9.9", adres=ADRES_WYDANIA)))

    with pytest.raises(Odmowa) as blad:
        _klient(_ustawienia(tmp_path, config), _srodowisko(tmp_path, port))

    assert blad.value.kod == "konfiguracja.aktualizacja_przy_starcie"
    assert port.zapytan == 0


def test_pasek_aktualizacji_pokazuje_numer_adres_i_co_dalej() -> None:
    wynik = WynikWersji(
        lokalna="0.2.1", najnowsza="v0.3.0", jest_nowa=True, adres=ADRES_WYDANIA, co_dalej=CO_DALEJ_LOKALNIE
    )

    oczekiwane = f"Jest nowsza wersja v0.3.0. Strona wydania: {ADRES_WYDANIA}. {CO_DALEJ_LOKALNIE}"
    assert stany.pasek_aktualizacji(wynik) == oczekiwane


def test_bez_wyniku_pasek_aktualizacji_jest_pusty() -> None:
    assert stany.pasek_aktualizacji(None) == ""


# Pasek środowiska KSeF: test ma pasek, produkcja i brak wpisu nie.


@pytest.mark.parametrize(
    ("tekst", "oczekiwane"),
    [
        ('[ksef]\nsrodowisko_domyslne = "test"\n', True),
        ('[ksef]\nsrodowisko_domyslne = "prod"\n', False),
        ("[ksef]\n", False),
        ("", False),
    ],
    ids=["test", "prod", "bez_klucza", "pusty_config"],
)
def test_pasek_srodowiska_tylko_dla_testu(tmp_path: Path, tekst: str, oczekiwane: bool) -> None:
    config = tmp_path / "config.toml"
    config.write_text(tekst, encoding="utf-8")

    assert stany.srodowisko_testowe(config) is oczekiwane


def test_pasek_srodowiska_bez_configu_to_brak_paska() -> None:
    assert stany.srodowisko_testowe(None) is False


def test_nagluwek_ramy_rysuje_pasek_srodowiska_i_pasek_wersji() -> None:
    rama = Rama(srodowisko_testowe=True, aktualizacja=ZDANIE_NOWEJ)

    html = _szablon("baza.html", rama)

    assert '<p class="pas pas-uwaga">Środowisko testowe. Wysyłka nie trafia do prawdziwego KSeF.</p>' in html
    assert f'<p class="pas pas-uwaga">{ZDANIE_NOWEJ}</p>' in html


def test_nagluwek_bez_stanow_nie_ma_zadnego_pasa() -> None:
    assert 'class="pas ' not in _szablon("baza.html", Rama())


# Brak połączenia: szablon z wpisanymi polami, który podmienia tylko komunikat.


def test_brak_polaczenia_ma_szablon_ktory_zostawia_wpisane_pola() -> None:
    html = _szablon("baza.html", Rama())

    assert '<template id="brak-polaczenia">' in html
    assert "Wpisane dane zostały w formularzu." in html


# Czekanie na wynik wysyłki: odpytanie co 2 s tylko o odczyt stanu, bez sesji.


def test_odpytanie_co_2_s_idzie_do_odczytu_stanu_bez_przedluzania_sesji() -> None:
    wynik = WynikWysylki(
        stan=StanWysylki.W_TOKU,
        odbiorca=Odbiorca.KSEF,
        co="fakturę FV/2026/17",
        odswiez="/wykonania/17/stan",
    )

    html = _szablon("wynik_wysylki.html", Rama(), _Ekran(tytul="Wynik wysyłki", wynik=wynik))

    assert 'hx-get="/wykonania/17/stan"' in html
    assert 'hx-trigger="every 2s"' in html
    assert "sesja" not in html
    assert "Możesz zamknąć tę stronę." in html


def test_wynik_nieznany_daje_sprawdz_stan_i_nie_daje_ponowienia() -> None:
    wynik = WynikWysylki(
        stan=StanWysylki.NIEZNANE,
        odbiorca=Odbiorca.KSEF,
        co="fakturę FV/2026/17",
        sprawdz=Czynnosc(etykieta="Sprawdź stan", adres="/wykonania/17"),
    )

    html = _szablon("wynik_wysylki.html", Rama(), _Ekran(tytul="Wynik wysyłki", wynik=wynik))

    assert "Sprawdź stan" in html
    assert 'name="id_polecenia"' not in html


def test_odrzucenie_pokazuje_sie_jako_odrzucenie_z_powodem() -> None:
    wynik = WynikWysylki(
        stan=StanWysylki.ODRZUCONE,
        odbiorca=Odbiorca.KSEF,
        co="fakturę FV/2026/17",
        powod=_ODMOWA,
    )

    html = _szablon("wynik_wysylki.html", Rama(), _Ekran(tytul="Wynik wysyłki", wynik=wynik))

    assert 'class="komunikat komunikat-blad"' in html
    assert "Faktura nie ma NIP nabywcy." in html


# Wygasła sesja przy żądaniu HTMX: 401 ze zdaniem w #komunikat, bez zapisu.


def test_zadanie_htmx_z_wygasla_sesja_pokazuje_zdanie_i_nic_nie_zapisuje(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path, None)
    sr = replace(srodowisko_bez_operacji(tmp_path), rejestr=REJESTR)
    app = utworz(ust, sr)
    podlacz_operacje(app, ust, sr)
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)

    odpowiedz = klient.post(
        "/wiecej/motyw",
        headers={"HX-Request": "true"},
        data={"csrf": CSRF, "id_polecenia": "a" * 32, "motyw": "CIEMNY"},
    )

    assert odpowiedz.status_code == 401
    assert "Sesja wygasła. Nic nie zapisano." in odpowiedz.text
    assert 'id="komunikat"' in odpowiedz.text
